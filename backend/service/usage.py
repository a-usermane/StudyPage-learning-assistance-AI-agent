"""Normalize optional provider counters without inventing charges."""
from collections import defaultdict
from decimal import Decimal
import math


def count(value):
    return value if type(value) is int and 0 <= value < 10**15 else None


def measure(config, usage, meta, estimated_input, estimated_output, complete):
    usage = usage if isinstance(usage, dict) else {}
    raw = meta.get('token_usage') or meta.get('usage') or {}
    if not isinstance(raw,dict):
        raw = {}
    incoming, outgoing = count(usage.get("input_tokens")), count(usage.get("output_tokens"))
    if incoming is None:
        incoming = count(raw.get('prompt_tokens',raw.get('input_tokens')))
    if outgoing is None:
        outgoing = count(raw.get('completion_tokens',raw.get('output_tokens')))
    src = 'reported' if None not in (incoming, outgoing) else 'estimated' if complete else 'unknown'
    if complete:
        incoming = estimated_input if incoming is None else incoming
        outgoing = estimated_output if outgoing is None else outgoing
    def detail(side, key):
        obj = usage.get(side+'_token_details')
        return count(obj.get(key)) if isinstance(obj,dict) else None
    read, write = detail('input','cache_read'), detail('input','cache_creation')
    if read is None:
        read = count(raw.get('prompt_cache_hit_tokens'))
    reasoning = detail('output','reasoning')
    prices = config.get('prices') or {}
    data = dict(source=src, input=incoming, output=outgoing, cache_read=read, cache_write=write,
                reasoning=reasoning, prices=prices, cost=None, currency=config.get('currency','CNY'),
                cost_source='unknown')
    for raw in (meta, meta.get('token_usage'), meta.get('usage'), usage):
        if not isinstance(raw,dict):
            continue
        amount, currency = raw.get('cost'), raw.get('currency')
        if isinstance(amount,dict):
            amount, currency = amount.get('amount'), amount.get('currency')
        if (type(amount) in (float,int) and 0 <= amount < 1e12 and isinstance(currency,str)
                and len(currency)==3 and currency.isalpha()):
            return dict(data,cost=amount,currency=currency.upper(),cost_source='reported')
    if incoming is None or outgoing is None or (read or 0)+(write or 0)>incoming:
        return data
    parts = {'input':incoming-(read or 0)-(write or 0),'output':outgoing,
             'cache_read':read or 0,'cache_write':write or 0}
    cost = Decimal(0)
    for k, n in parts.items():
        if n:
            price = prices.get(k)
            if price is None or not math.isfinite(price):
                return data
            cost += n * Decimal(str(price))
    return dict(data,cost=float(cost/1000000),cost_source='estimated')


def aggregate(rows):
    def bucket():
        return dict(calls=0,tokens=0,input=0,output=0,estimated=0,unknown=0,unpriced=0,
                    costs={},estimated_costs={})
    totals = bucket()
    groups = {k:defaultdict(bucket) for k in ('day','model','action')}
    for row in rows:
        if row['status']=='running':
            continue
        for b in [totals,*(v[row[k]] for k,v in groups.items())]:
            n = row.get('calls',1)
            b['calls'] += n
            for k in ('input','output'):
                b[k] += row.get(k) or 0
            b['tokens'] = b['input']+b['output']
            if row['source'] in ('estimated','unknown'):
                b[row['source']] += n
            if row.get('cost') is None:
                b['unpriced'] += n
            else:
                for name in ['costs']+(['estimated_costs'] if row.get('cost_source')=='estimated' else []):
                    coin = row['currency']
                    b[name][coin] = round(b[name].get(coin,0)+row['cost'],12)
    return dict(summary=totals,**groups)
