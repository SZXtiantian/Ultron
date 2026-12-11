import time
from agentic.sdk.errors import AgenticError

def remaining(row, name):
    limit = row['budget'][name]
    return None if limit is None else limit - row['spent'].get(name, 0)


def exhausted(row, name):
    left = remaining(row, name)
    return left is not None and left <= 0


def charge(row, **amounts):
    if time.time() >= row['deadline']:
        raise AgenticError('budget', 'Parent task deadline reached')
    for name, amount in amounts.items():
        if type(amount) is not int or amount < 0 or (remaining(row, name) is not None and amount > remaining(row, name)):
            raise AgenticError('budget','Parent budget exhausted: '+name)
    for name, amount in amounts.items():
        row['spent'][name] += amount


def reserve(row,key,prompt,limit):
    reservations=row.setdefault('model_reservations',{})
    previous=reservations.get(key)
    if previous:
        if previous['prompt_bound']!=prompt or previous['output_limit']!=limit:
            raise AgenticError('conflict','Reservation key reused with different bounds')
        return previous
    charge(row,model_calls=1,tokens=prompt+limit)
    reservation=dict(prompt_bound=prompt,output_limit=limit,state='reserved')
    reservations[key]=reservation
    return reservation


def settle(row,key,actual,*,sent=True):
    r=row['model_reservations'][key]
    if r['state']!='reserved':return
    if not sent:
        row['spent']['model_calls']-=1
        actual=0
    if type(actual) is int and actual>=0:
        row['spent']['tokens']+=actual-r['prompt_bound']-r['output_limit']
        r.update(state='settled',tokens=actual)
    else:
        r['state']='unknown'


def reconcile(row,key,actual):
    r=row['model_reservations'][key]
    if type(actual) is not int or actual<0:
        raise AgenticError('arguments','Invalid provider usage')
    if r['state']=='settled' and r['tokens']==actual:return
    if r['state']!='unknown':raise AgenticError('conflict','Reservation already reconciled')
    r['state']='reserved'
    settle(row,key,actual)
