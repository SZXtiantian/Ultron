"""Small explicit JSON Schema subset used by built-in SDK contracts.

No coercion of strings or booleans to numbers. Numeric input fields normalize to
float at the boundary; result validation preserves the provider's JSON types.
"""
from copy import deepcopy
import json
import math
import re
from agentic.sdk.errors import AgenticError


def validate(value, schema, *, code='arguments', defaults=False, path='$'):
    def fail(message):raise AgenticError(code,f'{path}: {message}')
    if 'oneOf' in schema:
        matches=[]
        for branch in schema['oneOf']:
            try:matches.append(validate(value,branch,code=code,defaults=defaults,path=path))
            except AgenticError:pass
        if len(matches)!=1:fail('does not match exactly one supported result variant')
        return matches[0]
    kind=schema.get('type')
    valid={'object':isinstance(value,dict),'array':isinstance(value,list),
           'string':isinstance(value,str),'boolean':isinstance(value,bool),'null':value is None,
           'integer':type(value) is int,'number':type(value) in (int,float) and math.isfinite(value)}
    if kind and not valid[kind]:fail('expected '+kind)
    if 'const' in schema and (type(value) is not type(schema['const']) or value!=schema['const']):fail('unexpected constant')
    if 'enum' in schema and value not in schema['enum']:fail('unsupported value')
    if kind in ('number','integer'):
        if 'minimum' in schema and value<schema['minimum']:fail('below minimum')
        if 'maximum' in schema and value>schema['maximum']:fail('above maximum')
        if 'exclusiveMinimum' in schema and value<=schema['exclusiveMinimum']:fail('must exceed minimum')
    if kind=='string':
        if len(value)<schema.get('minLength',0) or len(value)>schema.get('maxLength',1024*1024):fail('invalid string length')
        if 'pattern' in schema and not re.fullmatch(schema['pattern'],value):fail('invalid string format')
    if kind=='array':
        if not schema.get('minItems',0)<=len(value)<=schema.get('maxItems',100000):fail('invalid array length')
        return [validate(v,schema.get('items',{}),code=code,defaults=defaults,path=f'{path}[{i}]') for i,v in enumerate(value)]
    if kind=='object':
        if any(not isinstance(k,str) for k in value):fail('object keys must be strings')
        properties=schema.get('properties',{})
        if set(schema.get('required',[]))-value.keys():fail('missing required fields: '+', '.join(sorted(set(schema['required'])-value.keys())))
        extra=value.keys()-properties.keys();additional=schema.get('additionalProperties',True)
        if extra and additional is False:fail('unknown fields: '+', '.join(sorted(extra)))
        result={k:validate(v,properties.get(k,additional if isinstance(additional,dict) else {}),code=code,
                           defaults=defaults,path=f'{path}.{k}') for k,v in value.items()}
        if defaults:
            for k,field in properties.items():
                if k not in result and 'default' in field:result[k]=deepcopy(field['default'])
        return result
    return float(value) if defaults and kind=='number' else deepcopy(value)


def json_copy(value, *, code='result_contract'):
    try:
        raw=json.dumps(value,ensure_ascii=False,allow_nan=False)
        if len(raw.encode())>512*1024:raise ValueError('size')
        return json.loads(raw)
    except (TypeError,ValueError,OverflowError):
        raise AgenticError(code,'Expected finite JSON data no larger than 512 KiB') from None
