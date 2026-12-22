"""Bounded exhaustive XML access matrix, independent of converter internals."""
from itertools import product
import hashlib
import json

SHAPES = {
    'empty': '<root/>',
    'text': '<root>R</root>',
    'attributes': '<root a="A" b="B"/>',
    'single': '<root a="R"><child a="C">child<leaf>L</leaf></child><item a="I">one</item></root>',
    'repeated': '<root><child/><child a="two">second</child><child>third</child><item a="first">one<leaf>L1</leaf></item><item a="second">two<leaf>L2</leaf></item></root>',
    'nested': '<root><item><item>II</item><leaf a="A">L0</leaf><leaf>L1</leaf></item><item><child>C2</child></item><leaf>Rleaf</leaf></root>',
    'names': '<root a="A"><a.b>dot</a.b><p:child xmlns:p="urn:test" p:a="PA">ns</p:child><child><![CDATA[skip]]>text &amp; &lt;</child></root>',
    'unicode': '<root a="русский"> root \n<child a="">Привет &#x41;</child>tail<item>one</item><item>two</item></root>',
}
BRACKETS = ('["child"]', '["item"]', '["leaf"]', '[0]', '[1]', '[$key]')
SLASH = ('child', 'item', 'leaf', '0', '1', '@a')
EXTRA = ('[-1]', '[-0]', '[--0]', '[+0]', '[(0)]', '[1-1]', '[false]', '[true]', '[null]',
         '["!"]', '["@a"]', '["missing"]', '["a.b"]', '["p:child"]',
         '[lower("CHILD")]', '["ch"+"ild"]', '[$zero]', '[$idx]', '[$attr]', '[("child")]', '[+"child"]')
PRELUDE = '$key="child"\n$zero=0\n$idx=1\n$attr="@a"\n'


def paths():
    out = {}
    for depth in range(4):
        for chain in product(BRACKETS, repeat=depth):
            suffix = ''.join(chain)
            for base in ('$root', '$["root"]'):
                out[base + suffix] = 'bracket-depth-' + str(depth)
    for prefix in ('', '["child"]', '["item"]', '["item"][1]', '[0]'):
        for extra in EXTRA:
            for base in ('$root', '$["root"]'):
                out.setdefault(base+prefix+extra, 'selector-variants')
    for depth in range(1, 4):
        for chain in product(SLASH, repeat=depth):
            choices = [('/'+key,) if i == 0 or not key.isdecimal() else ('/'+key, '['+key+']')
                       for i, key in enumerate(chain)]
            for parts in product(*choices):
                out['$root'+''.join(parts)] = 'slash-depth-' + str(depth)
    return sorted(out.items())


def witness(variable):
    expressions = [variable, variable+'==null', 'is_list('+variable+')', 'length('+variable+')',
                   variable+'["!"]', variable+'["@a"]', variable+'[0]["!"]', variable+'[1]["!"]']
    return '+";"+'.join('coalesce(string('+expr+'),"<null>")' for expr in expressions)


def batch(name, raw, cases):
    chunks = ['XML="root"', 'time="2017-10-18T12:00:00Z"', PRELUDE.rstrip()]
    fields = {}
    for group in range((len(cases)+7)//8):
        acc = '$out'+str(group)
        chunks.append(acc+'=""')
        labels = []
        for i, (expr, family) in enumerate(cases[group*8:group*8+8], group*8):
            label = f'p{i:03d}'
            variable = '$value'+str(i)
            chunks.extend([variable+'='+expr, acc+'='+acc+'+"'+label+'="+'+witness(variable)+'+"|"'])
            labels.append({'label': label, 'expression': expr, 'family': family})
        field = 'datafield'+str(group+1)
        chunks.append(field+'='+acc)
        fields[field] = labels
    source = '\n'.join(chunks)+'\n'
    return {'name': name, 'source': source, 'raw': raw, 'mime': 'XML', 'fields': fields,
            'source_sha256': hashlib.sha256(source.encode()).hexdigest()}


def batches(limit=80):
    cases = paths()
    out = []
    for shape, raw in SHAPES.items():
        for start in range(0, len(cases), limit):
            out.append(batch(f'{shape}/{start//limit:03d}', raw, cases[start:start+limit]))
    return out


def replace_source(case, source, raw=None, mime=None):
    case = dict(case, source=source, source_sha256=hashlib.sha256(source.encode()).hexdigest())
    if raw is not None:
        case['raw'] = raw
    if mime is not None:
        case['mime'] = mime
    return case


def grouped(name, raw, cases, header='XML="root"', prelude=''):
    result = []
    for start in range(0, len(cases), 80):
        case = batch(name+f'/{start//80:03d}', raw, cases[start:start+80])
        source = case['source'].replace('XML="root"', header, 1)
        if prelude:
            source = source.replace('time="2017-10-18T12:00:00Z"', 'time="2017-10-18T12:00:00Z"\n'+prelude, 1)
        result.append(replace_source(case, source))
    return result


def context_cases():
    result = []
    cases = paths()
    raw = SHAPES['repeated']
    # Each of these profiles executes the entire same finite selector space.
    result += grouped('unbound', raw, cases, header='XML=""')
    saved = [(expr.replace('$["root"]', '$["saved"]').replace('$root', '$saved'), family)
             for expr, family in cases]
    # The initial key assignment inside generated code selects child; use a
    # literal in the dynamic expression instead so saved is the item node list.
    result += grouped('saved', raw, saved, prelude='$saved=$root[lower("ITEM")]')
    result += grouped('bang-xml', raw, cases, header='!XML="root"')
    for label, value in [('null', 'null'), ('scalar', '"replacement"'),
                         ('object', 'json(\'{"item":[{"leaf":"first","@a":"A"},{"leaf":"second"}],"child":{"leaf":"C"}}\')'),
                         ('array', 'json(\'[{"child":"first","@a":"A"},{"child":"second"}]\')')]:
        # All two-selector chains plus the extra selector families.
        short = [(expr, family) for expr, family in cases if 'depth-3' not in family]
        result += grouped('overwritten-'+label, raw, short, prelude='$root='+value)
    for case in grouped('JSON-parent-XML-child', raw, cases):
        source = 'JSON=""\ntime="2017-10-18T12:00:00Z"\nsubmessage("XML","s",'+json.dumps(raw,ensure_ascii=False)+')\nsubformula "s"\n'+case['source']+'endsubformula\n'
        result.append(replace_source(case, source, raw='{}', mime='JSON'))
    json_raw = '{"root":{"item":[{"leaf":"first","@a":"A"},{"leaf":"second"}],"child":{"leaf":"C"}}}'
    for case in grouped('XML-parent-JSON-child', json_raw, cases, header='JSON=""'):
        source = 'XML="root"\ntime="2017-10-18T12:00:00Z"\nsubmessage("JSON","s",'+json.dumps(json_raw)+')\nsubformula "s"\n'+case['source']+'endsubformula\n'
        result.append(replace_source(case, source, raw=raw, mime='XML'))
    other_raw = '<other a="O"><child>OC</child><item><leaf>OL</leaf></item></other>'
    for case in grouped('XML-parent-other-child', other_raw, cases, header='XML="other"'):
        # $root is intentionally ordinary inside the independently bound child.
        source = 'XML="root"\ntime="2017-10-18T12:00:00Z"\nsubmessage("XML","s",'+json.dumps(other_raw)+')\nsubformula "s"\n'+case['source']+'endsubformula\n'
        result.append(replace_source(case, source, raw=raw, mime='XML'))
    wrappers = []
    representatives = ['$root', '$root/0', '$root/child', '$root/item/1/@a',
                       '$root["item"]', '$root[$key]', '$root["item"][$idx]', '$root["child"]["!"]']
    for expr in representatives:
        for wrapped in ['coalesce('+expr+',"fallback")', 'coalesce(['+expr+'],null)[0]',
                        '$root[coalesce(string('+expr+'),"missing")]',
                        'if '+expr+'==null then "missing" else '+expr+' endif',
                        'switch string('+expr+') case "one" "one" case "two" "two" endswitch']:
            wrappers.append((wrapped, 'nested-expression'))
    result += grouped('nested', raw, wrappers)
    # Conditions run before body, so these avoid prelude-assigned variables.
    for i, expr in enumerate(['$root', '$root/0', '$root/child', '$root/item/1/@a', '$root["item"]',
                              '$root[lower("ITEM")]', '$root["item"][-0]', '$root["item"][1-1]']):
        for comparison in ('==null', '!=null'):
            case = batch(f'condition/{i}/{comparison}', raw, [(expr, 'condition')])
            source = case['source'].replace('XML="root"', 'XML="root"\nCOND='+expr+comparison, 1)
            result.append(dict(replace_source(case, source), allow_no_match=True))
    return result


def invalid_access_cases():
    raw = SHAPES['repeated']
    expressions = set()
    for base, suffix in product(['$root["item"]', '$root[0]', '$["root"]', '($root)',
                                 'json("{}")', '["x"]', '"x"', '1', 'null', 'false'],
                                ['/leaf/0', '/leaf[0]', '/0/leaf']):
        expressions.add(base+suffix)
    for prefix, key in product(['$root/item', '$root/item/0', '$root/item[1]'],
                               ['"leaf"', '$idx', '(0)', '+0', '-0', '1-1', 'false', 'null', '[0]', '0,1']):
        expressions.add(prefix+'['+key+']')
    for tail in ['/', '//leaf', '/@', '/@0', '/"leaf"', '/(0)', '/$key', '/+0', '/-0',
                 '/0.0', '/0e0', '/0x0', '/@a:ns', '/🙂', '/\n#only comment', '/leaf[0,]', '/leaf[]']:
        expressions.add('$root/item'+tail)
    rows = []
    for i, expr in enumerate(sorted(expressions)):
        for location in ['body', 'condition', 'child']:
            source = 'XML="root"\nreason='+expr+'\n'
            if location == 'condition':
                source = 'XML="root"\nCOND='+expr+'==null\nreason="bad"\n'
            if location == 'child':
                source = 'JSON=""\nid="bad"\nsubformula "s"\n'+source+'endsubformula\n'
            rows.append({'name': f'invalid/{i}/{location}', 'source': source, 'raw': raw, 'mime':'XML',
                         'source_sha256': hashlib.sha256(source.encode()).hexdigest(), 'fields':{},
                         'expression':expr, 'location':location})
    return rows


def edge_cases():
    result = []
    raw = '<root xmlns:p="urn:test" p:a="P" plain="Q"><p:child p:a="PC">Ns</p:child><корень>RU</корень><a-b>dash</a-b><a.b>dot</a.b><_child>under</_child></root>'
    names = ['p:child', 'child', 'корень', 'a-b', 'a.b', '_child', '@p:a', '@a', '@plain', '@xmlns:p', '!']
    tails = ['', '[0]', '[1]', '["!"]', '["@p:a"]', '[-0]', '[false]', '[null]']
    probes = []
    for name, tail, base in product(names, tails, ['$root', '$["root"]']):
        probes.append((base+'['+json.dumps(name,ensure_ascii=False)+']'+tail, 'qualified-name'))
    result += grouped('qualified-names', raw, probes)
    # Values selected here include astral code points and combining sequences.
    unicode_raw = '<root a="😀">👩‍💻😀é<child>😀</child><item a="😀">𝄞</item><item>é</item></root>'
    exprs = ['$root', '$root/0', '$root/child', '$root/item/0', '$root/item/1', '$root/@a',
             '$root[lower("ITEM")]', '$root["item"][0]["!"]', '$root/item[1]/0', '$root["item"][-0]']
    result += grouped('unicode-values', unicode_raw, [(expr,'unicode-value') for expr in exprs])
    pattern_raw = '<root a="A">R<child>x</child><item>I</item></root>'
    exprs = ['$root', '$root/0', '$root/child', '$["root"]["child"]', '$root[lower("CHILD")]', '$root/@a']
    patterns = ['', 'root', 'root.child', ' root . child ', 'root.item', 'root.child = "x"',
                'root.child=null', 'root=null', 'root=true', 'root=false', 'root=0', 'missing',
                'ROOT', 'root.child.missing', 'root.item=0', 'root.child = null']
    for i, pattern in enumerate(patterns):
        case = batch('pattern/'+str(i), pattern_raw, [(expr,'pattern-binding') for expr in exprs])
        source = case['source'].replace('XML="root"', 'XML='+json.dumps(pattern),1)
        result.append(dict(replace_source(case, source), allow_no_match=True))
    # Native appendix runtime was previously only compile-checked.
    source='XML="root"\ntime="2017-10-18T12:00:00Z"\n'
    for name, appendix in [
        ('appendix-array', '$v=json(\'{"rows":[{"k":"first"},{"k":"second"}]}\')\ndatafield1=$v/rows/k\ndatafield2=string($v["rows"]["k"]==null)\n'),
        ('appendix-root', 'datafield1=string($root/child)\ndatafield2=string($root/child==null)\ndatafield3=string($root["child"]==null)\n'),
    ]:
        result.append({'name':name,'source':source,'raw':pattern_raw,'mime':'XML','fields':{},
                       'appendix':appendix,'source_sha256':hashlib.sha256(source.encode()).hexdigest()})
    return result


def invalid_pattern_cases():
    result=[]
    for i,pattern in enumerate(['root/child','root[0]','root child','root..child','@root',
                                'root.child[0]','root.child!=null','root=1.0','root=-1',
                                'root=9223372036854775808','root.корень','root:@a']):
        source='XML='+json.dumps(pattern,ensure_ascii=False)+'\ntime="2017-10-18T12:00:00Z"\nreason="pattern"\n'
        result.append({'name':'invalid-pattern/'+str(i),'source':source,'raw':SHAPES['single'],
                       'mime':'XML','fields':{},'source_sha256':hashlib.sha256(source.encode()).hexdigest()})
    return result


def binding_cases():
    raw = SHAPES['repeated']
    result = grouped('dotted-pattern', raw, paths(), header='XML="root.child"')
    dotted = [(expr.replace('$["root"]', '$["root.child"]').replace('$root', '$root.child'), family)
              for expr, family in paths()]
    value = 'json(\'{"child":[{"leaf":"first","@a":"A"},{"leaf":"second"}],"item":{"leaf":"I"}}\')'
    result += grouped('dotted-variable', raw, dotted, prelude='$root.child='+value)
    functions = [(value+expr[len('$root'):], 'function-base') for expr, family in paths()
                 if expr.startswith('$root[') and 'depth-3' not in family]
    result += grouped('function-base', raw, functions)
    return result


def build_cases():
    """Return the complete frozen domain, including explicit negative cases."""
    groups = [('matrix', batches()), ('scopes', context_cases()),
              ('syntax', invalid_access_cases()), ('edges', edge_cases()+invalid_pattern_cases()),
              ('bindings', binding_cases())]
    return [dict(case, name=group+'/'+case['name']) for group, cases in groups for case in cases]
