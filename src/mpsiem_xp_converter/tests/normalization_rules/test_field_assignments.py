import pytest

from mpsiem_xp_converter import ConversionStatus, NormRuleInput, NormRulesInput, convert_norm_rules
from mpsiem_xp_converter.lib.xp_converter import Lexer, Parser, translate_block_to_vrl, translate_to_vrl
from mpsiem_xp_converter.lib.xp_converter.vrl_translator import to_vrl


# Canonical XP spellings from the taxonomy, independent of the emitter's flat-key table.
FIELDS = {
    'number': '''
        src.port dst.port assigned_src_port assigned_dst_port src.geo.asn dst.geo.asn
        external_src.geo.asn external_dst.geo.asn duration logon_type object.num_value
        count count.bytes count.bytes_in count.bytes_out count.packets count.packets_in
        count.packets_out count.subevents numfield1 numfield2 numfield3 numfield4 numfield5
        bad.risk_score bad.risk_score_raw bad.triggered_rule_score_raw bad.clustering.cluster_size
        incident.aggregation.timeout
    ''',
    'ipaddr': 'src.ip dst.ip assigned_src_ip assigned_dst_ip event_src.ip nas_ip external_src.ip external_dst.ip recv_ipv4 recv_ipv6',
    'macaddr': 'src.mac dst.mac event_src.mac external_src.mac external_dst.mac',
    'datetime': 'time start_time original_time recv_time',
    'bool': 'bad.hack_tracker.is_hacker',
    'string': 'action custom.unlisted Src.port',
}


@pytest.mark.parametrize('field,kind', [(field, kind) for kind, names in FIELDS.items() for field in names.split()])
def test_taxonomy_assignment(field, kind):
    target = f'."{field.replace(".", "_")}"'
    body = translate_block_to_vrl(f'{field} = $value\n')
    if kind == 'bool':
        assert body == f'{target} = ."$value"\n'
    else:
        assert body == f'{target} = mp_{kind}(."$value")\n'


@pytest.mark.parametrize('field', [names.split()[0] for names in FIELDS.values()])
def test_null_is_written_directly_for_every_field_type(field):
    assert translate_block_to_vrl(f'{field} = null\n') == f'."{field.replace(".", "_")}" = null\n'


@pytest.mark.parametrize('field,source,expected', [
    ('action', '"terminate"', '"terminate"'),
    ('msgid', r'"\u0001"', 'decode_base64!("AQ==")'),
    ('msgid', r'"\t"', r'"\t"'),
    ('msgid', '"{{ vrl_tmp_p }}"', 'mp_string("{{ vrl_tmp_p }}")'),
    ('msgid', 'buffer_from_base64("/w==")', 'mp_string(mp_buffer_from_base64("/w=="))'),
    ('src.port', 'true', 'mp_number(true)'),
    ('src.port', '"443"', 'mp_number("443")'),
    ('src.port', '-42', 'mp_number(mp_uminus(42))'),
    ('src.port', '-9223372036854775808', 'mp_number(mp_uminus(9223372036854775808))'),
    ('src.port', '9223372036854775807', '9223372036854775807'),
    ('src.port', '-9223372036854775809', 'mp_number(mp_uminus(9223372036854775809))'),
    ('src.port', '9223372036854775808', 'mp_number(9223372036854775808)'),
    ('bad.hack_tracker.is_hacker', 'true', 'true'),
    ('bad.hack_tracker.is_hacker', 'false', 'false'),
    ('msgid', 'string($zntf_status)', 'mp_string(."$zntf_status")'),
    ('msgid', 'string(string($v))', 'mp_string(mp_string(."$v"))'),
    ('reason', 'lower($v)', 'mp_lower(."$v")'),
    ('action', '+(upper($v))', '(mp_upper(."$v"))'),
    ('reason', 'strip($v, "<", ">")', 'mp_strip(."$v", "<", ">")'),
    ('reason', 'substr($v, 0, 2)', 'mp_substr(."$v", 0, 2)'),
    ('reason', 'join($v)', 'mp_join(."$v")'),
    ('reason', 'join($v, ",")', 'mp_join(."$v", ",")'),
    ('reason', 'string(lower($v))', 'mp_string(mp_lower(."$v"))'),
    ('reason', 'join($v, ",", 1)', 'mp_string(mp_join(."$v", ",", 1))'),
    ('reason', 'lower()', 'mp_string(mp_lower())'),
    ('reason', 'lower($v)[0]', 'mp_string(mp_get(mp_lower(."$v"), [0]))'),
    ('reason', '-lower($v)', 'mp_string(mp_uminus(mp_lower(."$v")))'),
    ('reason', 'not lower($v)', 'mp_string(mp_not(mp_lower(."$v")))'),
    ('reason', 'upper($v) + 1', 'mp_string(mp_add(mp_upper(."$v"), 1))'),
    ('reason', 'if $v then upper($v) endif',
     'mp_string({if mp_bool(."$v") {\n  mp_upper(."$v")\n} else {\n  null\n}})'),
    ('reason', 'switch $v case 1 lower($v) endswitch',
     'mp_string(switch_hash(\n  ."$v",\n  null,\n  [1],\n  {\n    mp_lower(."$v")\n  },\n))'),
    ('src.port', 'lower($v)', 'mp_number(mp_lower(."$v"))'),
    ('msgid', '+(string($v))', '(mp_string(."$v"))'),
    ('src.port', 'number($v)', 'mp_number(."$v")'),
    ('time', 'datetime($v)', 'mp_datetime(."$v")'),
    ('src.mac', 'macaddr($v)', 'mp_macaddr(."$v")'),
    ('src.ip', '"web-01"', 'mp_ipaddr("web-01")'),
    ('src.ip', '12', 'mp_ipaddr(12)'),
    ('src.ip', 'ipaddr($v)', 'mp_ipaddr(."$v")'),
    ('src.ip', 'ipaddr(ipaddr($v))', 'mp_ipaddr(mp_ipaddr(."$v"))'),
    ('src.ip', '+(ipaddr($v))', '(mp_ipaddr(."$v"))'),
    ('src.ip', 'ipaddr($v)[0]', 'mp_ipaddr(mp_get(mp_ipaddr(."$v"), [0]))'),
    ('src.ip', '$row["address"]', 'mp_ipaddr(mp_get(."$row", ["address"]))'),
    ('bad.hack_tracker.is_hacker', '[]', '[]'),
    ('bad.hack_tracker.is_hacker', '"false"', '"false"'),
    ('src.ip', 'ipv4($v)', 'mp_ipv4(."$v")'),
    ('src.ip', 'ipv6($v)', 'mp_ipv6(."$v")'),
    ('bad.hack_tracker.is_hacker', 'bool(null)', 'mp_bool(null)'),
    ('src.port', 'number16($v)', 'mp_number(mp_number16(."$v"))'),
    ('msgid', 'string($v, 1)', 'mp_string(mp_string(."$v", 1))'),
    ('msgid', 'string()', 'mp_string(mp_string())'),
    ('msgid', 'string($v)[0]', 'mp_string(mp_get(mp_string(."$v"), [0]))'),
    ('src.port', '- number($v)', 'mp_number(mp_uminus(mp_number(."$v")))'),
    ('msgid', 'not string($v)', 'mp_string(mp_not(mp_string(."$v")))'),
    ('src.port', '1 + 2', 'mp_number(mp_add(1, 2))'),
])
def test_field_cast_uses_the_whole_expression(field, source, expected):
    assert translate_block_to_vrl(f'{field} = {source}\n') == f'."{field.replace(".", "_")}" = {expected}\n'


def test_boolean_operators_and_field_name_prefixes():
    tokens = Lexer().tokenize("not(original_time==null or anderson==null) and not.flag || or1 && and_1")
    assert [(t.type, t.value) for t in tokens if t.type in ('ID', 'AND', 'OR', 'NOT')] == [
        ('NOT', 'not'), ('ID', 'original_time'), ('OR', 'or'), ('ID', 'anderson'),
        ('AND', 'and'), ('ID', 'not.flag'), ('OR', 'or'), ('ID', 'or1'),
        ('AND', 'and'), ('ID', 'and_1'),
    ]
    body = translate_block_to_vrl('original_time = recv_time\nif not (original_time == null or anderson == null) and not.flag then reason = "ok" endif\n')
    assert '."original_time" = mp_datetime(."recv_time")' in body
    assert 'mp_or(mp_eq(."original_time", null), mp_eq(."anderson", null))' in body


def test_capture_condition_and_xp_variables_keep_their_types():
    rule = translate_to_vrl('''TEXT = '{src.port=NUMBER}'
COND = if true then src.port = "80" endif
$logon_type = "3"
logon_type = $logon_type
''', None, None).rule_info
    assert rule.grok.pattern == '{src.port=NUMBER}'
    assert '."src_port" = "80"' in rule.condition
    assert 'vrl_tmp_logon_type = "3"' in rule.body
    assert '."logon_type" = mp_number(vrl_tmp_logon_type)' in rule.body
    assert translate_block_to_vrl('$logon_type = "3"\ncount.bytes_in = $logon_type\n') == (
        '."$logon_type" = "3";\n."count_bytes_in" = mp_number(."$logon_type")\n'
    )


def test_explicit_cast_and_branch_results():
    body = translate_block_to_vrl('''msgid = number("3")
src.port = if true then dst.port = "443" dst.port else 80 endif
time = switch $v case 1 $date endswitch
''')
    assert '."msgid" = mp_string(mp_number("3"))' in body
    assert '."src_port" = mp_number({if ' in body and '\n}});' in body
    assert '."dst_port" = mp_number("443")' in body
    assert '."time" = mp_datetime(switch_hash(' in body and body.endswith('))\n')


def test_nested_ip_and_bool_assignments_keep_switch_values():
    source = '''JSON = ''
src.ip = switch $flag
    case 1 bad.hack_tracker.is_hacker = $value $v4
    case $other dst.ip = $v6 dst.ip
endswitch
'''
    ast = Parser().parse(Lexer().tokenize(source)).rule
    body = to_vrl(ast, 0)
    assert to_vrl(ast, 0) == body
    assert body.startswith('."src_ip" = mp_ipaddr({if ')
    assert '."bad_hack_tracker_is_hacker" = ."$value"' in body
    assert '."dst_ip" = mp_ipaddr(."$v6")' in body


def test_check_point_and_garda_fallbacks():
    rule = translate_to_vrl('''JSON = ''
src.ip = $src
if src.ip == null then src.hostname = $src endif
src.mac = $kv["smac"]
if src.mac == null then submessage("JSON", "app_field_correction", $raw) endif
subformula "app_field_correction"
JSON = ''
src.mac = $backup
endsubformula
''', None, None)
    body = rule.rule_info.body
    assert '."src_ip" = mp_ipaddr(."$src");' in body
    assert 'if mp_bool(mp_eq(."src_ip", null))' in body
    assert '."src_hostname" = mp_string(."$src")' in body
    assert '."src_mac" = mp_macaddr(mp_get(."$kv", ["smac"]))' in body
    assert 'if mp_bool(mp_eq(."src_mac", null))' in body
    assert '. = mp_submessage("JSON", "app_field_correction", ."$raw", .)' in body
    assert rule.subformulas['app_field_correction'][0].body == '."src_mac" = mp_macaddr(."$backup")\n'


def test_windows_logon_and_failed_rule_are_isolated():
    good = '''EVENTLOG = 'EventID="4625"'
logon_type = $Data["LogonType"]
if in_list([3,8,10], logon_type) then logon_auth_method = "remote" endif
src.port = "80"
src.port = "abc"
'''
    output = convert_norm_rules(NormRulesInput(rules=[
        NormRuleInput(id='bad', name='bad', formula='JSON = ""\nlogon_type = = 3\n'),
        NormRuleInput(id='good', name='good', formula=good),
    ]))
    assert [r.status for r in output.results] == [ConversionStatus.FAILURE, ConversionStatus.SUCCESS]
    assert output.results[0].error_message.startswith(
        "Возникла непредвиденная ошибка при конвертации правила: Unexpected token 'ASSIGN'"
    )
    assert [r.uuid for r in output.rules] == ['good']
    body = output.rules[0].rule_info.body
    assert '."logon_type" = mp_number(mp_get(."$Data", ["LogonType"]))' in body
    assert 'mp_in_list([3,8,10], ."logon_type")' in body
    assert '."logon_auth_method" = "remote"' in body
    assert '."src_port" = mp_number("80");\n."src_port" = mp_number("abc")' in body


def test_direct_and_converted_assignments_across_rule_scopes():
    rule = '''JSON = ""
COND = if true then src.port = "80" endif
$port = "443"
src.port = number($port)
if true then
    action = "terminate"
    msgid = $port
    submessage("JSON", "child", $raw)
endif
subformula "child"
    JSON = ""
    dst.port = 443
    src.ip = $src
    reason = $v
    bad.hack_tracker.is_hacker = $flag
endsubformula
'''
    result = convert_norm_rules(NormRulesInput(rules=[
        NormRuleInput(id='main', name='main', formula=rule),
        NormRuleInput(id='appendix', name='appendix.xp', formula='src.ip = null\ndst.ip = $v\n'),
    ]))
    assert all(row.status == ConversionStatus.SUCCESS for row in result.results)
    main, = result.rules
    assert '."src_port" = "80"' in main.rule_info.condition
    assert '."$port" = "443";\n."src_port" = mp_number(."$port")' in main.rule_info.body
    assert '."action" = "terminate";\n  ."msgid" = mp_string(."$port")' in main.rule_info.body
    assert '. = mp_submessage("JSON", "child", ."$raw", .)' in main.rule_info.body
    assert main.subformulas['child'][0].body == (
        '."dst_port" = 443;\n."src_ip" = mp_ipaddr(."$src");\n'
        '."reason" = mp_string(."$v");\n."bad_hack_tracker_is_hacker" = ."$flag"\n'
    )
    assert result.appendix == '."src_ip" = null;\n."dst_ip" = mp_ipaddr(."$v")\n'


def test_string_assignments_across_rule_scopes():
    rule = translate_to_vrl('''JSON = ""
COND = if true then reason = src.hostname endif
$v = lower($raw)
reason = src.hostname
action = upper($v)
subformula "nested"
JSON = ""
reason = coalesce(src.hostname, src.ip)
action = upper($v)
endsubformula
''', None, None)
    assert rule.rule_info.condition == '{if mp_bool(true) {\n  ."reason" = ."src_hostname"\n} else {\n  null\n}}'
    assert rule.rule_info.body == (
        '."$v" = mp_lower(."$raw");\n."reason" = mp_string(."src_hostname");\n."action" = mp_upper(."$v")\n'
    )
    assert rule.subformulas['nested'][0].body == (
        '."reason" = mp_string(mp_coalesce([."src_hostname", ."src_ip"]));\n."action" = mp_upper(."$v")\n'
    )


def test_appendix_text_field_reads_after_conditional_write():
    body = translate_block_to_vrl('''
if $flag then src.hostname = $raw elif $clear then src.hostname = null else event_src.fqdn = event_src.hostname endif
event_src.host = coalesce(event_src.fqdn, event_src.hostname, event_src.ip, recv_ipv4, recv_ipv6)
src.host = coalesce(src.fqdn, src.hostname, src.ip, src.mac)
dst.host = coalesce(dst.fqdn, dst.hostname, dst.ip, dst.mac)
''')
    assert body == (
        '{if mp_bool(."$flag") {\n  ."src_hostname" = mp_string(."$raw")\n'
        '} else if mp_bool(."$clear") {\n  ."src_hostname" = null\n'
        '} else {\n  ."event_src_fqdn" = ."event_src_hostname"\n}};\n'
        '."event_src_host" = mp_coalesce([."event_src_fqdn", ."event_src_hostname", ."event_src_ip", ."recv_ipv4", ."recv_ipv6"]);\n'
        '."src_host" = mp_coalesce([."src_fqdn", ."src_hostname", ."src_ip", ."src_mac"]);\n'
        '."dst_host" = mp_coalesce([."dst_fqdn", ."dst_hostname", ."dst_ip", ."dst_mac"])\n'
    )


@pytest.mark.parametrize('source', [
    '$raw', 'src.port', 'time', 'bad.hack_tracker.is_hacker', '$row["name"]', 'src.hostname[$key]', 'not src.hostname',
])
def test_appendix_only_copies_simple_text_fields(source):
    for expr in (source, f'coalesce(src.hostname, {source})'):
        assert translate_block_to_vrl(f'reason = {expr}').startswith('."reason" = mp_string(')


def test_appendix_coalesce_requires_at_least_one_source():
    assert translate_block_to_vrl('reason = coalesce()') == '."reason" = mp_string(mp_coalesce([]))\n'
    assert translate_block_to_vrl('reason = coalesce(src.mac)') == '."reason" = mp_coalesce([."src_mac"])\n'


@pytest.mark.parametrize('statement', [
    'if $flag then submessage("TEXT", "s", $raw) endif',
    'if $flag then $v = 1 elif unknown($raw) then $v = 2 endif',
    'if $flag then $v = 1 else $v = lower(submessage("TEXT", "s", $raw)) endif',
    'if $flag then if unknown($raw) then $v = 1 endif endif',
    '$v = $raw[unknown(1)]',
    '$v = [unknown(1)]',
])
def test_unknown_appendix_effect_disables_all_field_copies(statement):
    body = translate_block_to_vrl(
        f'reason = src.hostname\n{statement}\nsrc.host = coalesce(src.hostname, src.mac)\naction = upper($v)'
    )
    assert body.startswith('."reason" = mp_string(."src_hostname");\n')
    assert body.endswith('."src_host" = mp_string(mp_coalesce([."src_hostname", ."src_mac"]));\n."action" = mp_upper(."$v")\n')
