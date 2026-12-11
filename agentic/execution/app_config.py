"""App manifests and validated user overrides. No App imports or SDK execution."""
from copy import deepcopy
from dataclasses import dataclass
import math
from pathlib import Path
import re

from agentic.config import tomllib
from agentic.sdk.errors import AgenticError
from agentic.sdk.schema import json_copy,validate

ID=re.compile(r"[a-z][a-z0-9_]{0,63}\Z")


def checked_path(root,path):
    root=Path(root).resolve();path=Path(path)
    if not path.is_absolute():path=root/path
    if not path.resolve().is_relative_to(root) or any(p.is_symlink() for p in [path,*path.parents] if p.is_relative_to(root)):
        raise AgenticError('app_path','App path escapes root or uses a symlink')
    return path


def read_toml(path,code):
    try:
        with path.open('rb') as stream:return tomllib.load(stream)
    except (OSError,tomllib.TOMLDecodeError) as error:
        raise AgenticError(code,'Cannot read App configuration: '+str(path),{'reason':str(error)}) from None


def config_schema(defaults,rules):
    """Flat scalar settings, with types/bounds declared once in the manifest."""
    if not isinstance(defaults,dict) or not isinstance(rules,dict) or set(defaults)!=set(rules):
        raise AgenticError('app_manifest','config and config_schema must declare the same settings')
    for name,rule in rules.items():
        if (not isinstance(rule,dict) or rule.get('type') not in ('number','integer','string','boolean') or
                set(rule)-{'type','minimum','maximum','minLength','maxLength','enum','description'}):
            raise AgenticError('app_manifest','Invalid configuration schema: '+name)
        if 'description' in rule and not isinstance(rule['description'],str):
            raise AgenticError('app_manifest','Invalid configuration description: '+name)
        for key in ('minimum','maximum'):
            if key in rule and (rule['type'] not in ('number','integer') or type(rule[key]) not in (int,float) or not math.isfinite(rule[key])):
                raise AgenticError('app_manifest','Invalid numeric constraint: '+name)
        for key in ('minLength','maxLength'):
            if key in rule and (rule['type']!='string' or type(rule[key]) is not int or rule[key]<0):
                raise AgenticError('app_manifest','Invalid string constraint: '+name)
        for low,high in (('minimum','maximum'),('minLength','maxLength')):
            if low in rule and high in rule and rule[low]>rule[high]:
                raise AgenticError('app_manifest','Reversed configuration bounds: '+name)
        if 'enum' in rule:
            if not isinstance(rule['enum'],list) or not rule['enum']:
                raise AgenticError('app_manifest','Invalid configuration enum: '+name)
            for item in rule['enum']:
                validate(item,{k:v for k,v in rule.items() if k!='enum'},code='app_manifest',path=name)
    return {'type':'object','properties':deepcopy(rules),'required':list(defaults),'additionalProperties':False}


@dataclass(frozen=True)
class Manifest:
    metadata:dict
    defaults:dict
    schema:dict
    path:Path


def read_manifest(root,app_id):
    root=Path(root).resolve()
    if not isinstance(app_id,str) or not ID.fullmatch(app_id):
        raise AgenticError('app_manifest','Invalid App ID')
    path=checked_path(root,root/'apps'/app_id/'app.toml')
    value=read_toml(path,'app_manifest')
    required={'id','description','parameters'}
    if not required<=value.keys() or set(value)-required-{'optional_parameters','config','config_schema','resource_scopes','execution'} or value['id']!=app_id:
        raise AgenticError('app_manifest','Invalid App identity or unsupported manifest field')
    scopes=value.get('resource_scopes',{})
    if not isinstance(scopes,dict) or any(not isinstance(v,list) or not v or any(not isinstance(n,str) or not n.startswith(('robot.','mock.')) for n in v) for v in scopes.values()):
        raise AgenticError('app_manifest','Invalid App resource scopes')
    parameters=value['parameters'];optional=value.get('optional_parameters',[])
    if (not isinstance(value['description'],str) or not isinstance(parameters,list) or not isinstance(optional,list) or
            any(not isinstance(v,str) or not v.isidentifier() or v.startswith('_') for v in parameters+optional) or
            len(set(parameters+optional))!=len(parameters+optional) or 'context' in parameters+optional):
        raise AgenticError('app_manifest','Invalid or duplicate App parameter names')
    defaults=value.get('config',{});schema=config_schema(defaults,value.get('config_schema',{}))
    defaults=validate(json_copy(defaults,code='app_manifest'),schema,code='app_manifest',defaults=True,path=app_id+'.config')
    metadata={key:value[key] for key in ('id','description','parameters','optional_parameters') if key in value}
    if 'execution' in value:
        from agentic.execution.app_contract import CONTRACT
        metadata['execution'] = validate(value['execution'], CONTRACT, code='app_manifest')
    if scopes:
        metadata['resource_scopes'] = scopes
    return Manifest(metadata,defaults,schema,path)


def effective_config(root,app_id):
    root=Path(root).resolve();manifest=read_manifest(root,app_id)
    user=checked_path(root,root/'config/apps'/(app_id+'.toml'))
    overrides=read_toml(user,'app_configuration') if user.is_file() else {}
    overrides=validate(json_copy(overrides,code='app_configuration'),{**manifest.schema,'required':[]},code='app_configuration',defaults=True,path=app_id+'.overrides')
    values=validate({**manifest.defaults,**overrides},manifest.schema,code='app_configuration',defaults=True,path=app_id+'.config')
    return {'kind':'app_config','app_id':app_id,'values':values,
            'sources':{key:'user' if key in overrides else 'app' for key in values},
            'defaults_path':str(manifest.path),'override_path':str(user),'overrides_present':user.is_file()}
