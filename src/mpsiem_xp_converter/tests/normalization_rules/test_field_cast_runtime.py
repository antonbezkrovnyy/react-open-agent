"""Run generated rules against Saturn when MPSIEM_RUST_ROOT points to a release build."""
import json
import os
from pathlib import Path
import subprocess

import pytest

from mpsiem_xp_converter import (
    ConversionStatus, NormRuleInput, NormRulesInput, convert_norm_rules, dump_norm_rules_to_string,
)
from tools.run_xml_matrix_acceptance import build_checker


@pytest.mark.infra
@pytest.mark.skipif(not os.getenv('MPSIEM_RUST_ROOT'), reason='requires a built Saturn mpsiem library')
def test_generated_field_casts_in_saturn(tmp_path):
    cases = []

    def add(name, body, inputs, expected, appendix=None):
        rules = [NormRuleInput(id='main', name=name, formula='JSON = ""\n' + body)]
        if appendix:
            rules.append(NormRuleInput(id='appendix', name='appendix.xp', formula=appendix))
        result = convert_norm_rules(NormRulesInput(rules=rules))
        assert all(row.status == ConversionStatus.SUCCESS for row in result.results), result.results
        path = tmp_path / f'{name}.yml'
        path.write_text(dump_norm_rules_to_string(result))
        cases.append(dict(name=name, raw=json.dumps(inputs), mime='JSON',
                          yaml_file=path.name, fields={}, expected=expected))

    # A counter inside the RHS exposes duplicate evaluation in either IP or Bool.
    body = '''
count = 0
src.ip = if true then count = count + 1 $addr endif
if src.ip == null then src.hostname = $addr endif
datafield2 = in_list([$addr], src.ip)
bad.hack_tracker.is_hacker = if true then count = count + 1 $flag endif
datafield1 = if bad.hack_tracker.is_hacker == null then "null"
             elif in_list([true], bad.hack_tracker.is_hacker) then "true" else "false" endif
'''
    addresses = ['web-01', '192.0.2.1', '2001:db8::1']
    for i, (flag, value) in enumerate([
        ([], True), ({}, True), (0.0, True), (0, False), ('FaLsE', False), ('', False),
        ('0', False), (None, None), (True, True), (False, False),
    ]):
        addr = addresses[i % len(addresses)]
        observed_flag = 'null' if flag is None else str(flag is True).lower()
        expected = {'count': 2, 'datafield1': observed_flag, 'datafield2': str(addr != 'web-01').lower()}
        if addr == 'web-01':
            expected['src_hostname'] = addr
        else:
            expected['src_ip'] = addr
        if value is not None:
            expected['bad_hack_tracker_is_hacker'] = value
        add(f'address-flag-{i}', body, dict(addr=addr, flag=flag), expected)
    add('leading-space', 'bad.hack_tracker.is_hacker = " false"', {}, {'bad_hack_tracker_is_hacker': True})

    for i, value in enumerate([3, ['x'], {'x': 1}, None]):
        expected = dict(action='custom_action', datafield1='null')
        if value == 3:
            expected.update(msgid='3', datafield1='string')
        add(f'string-{i}', '''
msgid = "previous"
msgid = $v
action = "custom_action"
datafield1 = if in_list(["3"], msgid) then "string" elif msgid == null then "null" endif
''', {'v': value}, expected)

    add('large-integer', '''
numfield1 = "9007199254740993"
reason = string(numfield1)
''', {}, dict(numfield1=9007199254740992, reason='9007199254740993'))
    add('overwrite-number', '''
src.port = "443"
datafield1 = in_list([443], src.port)
src.port = "invalid"
datafield2 = src.port == null
''', {}, dict(datafield1='true', datafield2='true'))

    add('direct-assignments', '''
count = 0
msgid = string(if true then count = count + 1 $v endif)
datafield1 = in_list(["3"], msgid)
src.port = number("443")
datafield2 = in_list([443], src.port)
msgid = string([])
datafield3 = msgid == null
src.port = null
datafield4 = src.port == null
''', {'v': 3}, dict(count=1, datafield1='true', datafield2='true', datafield3='true', datafield4='true'))

    add('template-and-bytes', '''
$p = 3
msgid = "{{ vrl_tmp_p }}"
datafield1 = in_list(["3"], msgid)
datafield2 = in_list([3], msgid)
reason = buffer_from_base64("/w==")
datafield3 = in_list(["�"], reason)
''', {}, dict(msgid='3', reason='�', datafield1='true', datafield2='false', datafield3='true'))

    calls = [
        'lower(if true then count = count + 1 $v endif)', 'upper($v)',
        'strip($v, "<", ">")', 'substr($v, 0, 2)', 'join($xs)', 'join($xs, ",")',
    ]
    for name, value, parts, results in [
        ('unicode', 'Éж', ['É', 'ж'], ['éж', 'ÉЖ', 'Éж', 'Éж', 'Éж', 'É,ж']),
        ('empty', '', [], [''] * 6),
        ('null', None, None, [None] * 6),
        ('wrong-type', 7, 7, [None] * 6),
        # E2 82 41 contains a truncated UTF-8 sequence followed by A. join
        # converts each invalid byte via XP string(), the other calls decode text.
        ('bytes', None, None, ['�a', '�A', '�A', '�A', '��Ax', '��A,x']),
    ]:
        inputs = dict(v=value, xs=parts, expected=results)
        statements = ['count = 0']
        if name == 'bytes':
            statements += ['$v = buffer_from_base64("4oJB")', '$xs = [$v, "x"]']
        expected = {'count': 1}
        for index, call in enumerate(calls):
            field = f'datafield{index + 1}'
            probe = f'probe{index + 1}'
            statements += [f'{field} = "old"', f'{field} = {call}',
                           f'{probe} = in_list([$expected[{index}]], {field})']
            expected[probe] = 'true'
            if results[index] is not None:
                expected[field] = results[index]
        add(f'string-functions-{name}', '\n'.join(statements), inputs, expected)

    host_body = '''
event_src.title = $title
event_src.hostname = $host
event_src.fqdn = $fqdn
src.hostname = $host
src.ip = $ip
src.mac = $mac
src.host = "old"
dst.host = "old"
'''
    host_appendix = '''
if event_src.title == "windows" and event_src.fqdn == null then event_src.fqdn = event_src.hostname endif
if $rewrite then src.hostname = $raw endif
event_src.host = coalesce(event_src.fqdn, event_src.hostname)
src.host = coalesce(src.hostname, src.ip, src.mac)
dst.host = coalesce(dst.hostname, dst.ip, dst.mac)
'''
    for name, inputs, expected in [
        ('copy', dict(title='windows', host='server'), dict(event_src_title='windows',
         event_src_hostname='server', event_src_fqdn='server', event_src_host='server', src_hostname='server', src_host='server')),
        ('priority', dict(host='server', fqdn='server.test', ip='192.0.2.1'), dict(event_src_hostname='server',
         event_src_fqdn='server.test', event_src_host='server.test', src_hostname='server', src_host='server', src_ip='192.0.2.1')),
        ('empty', dict(host='', ip='192.0.2.1'), dict(event_src_hostname='', event_src_host='',
         src_hostname='', src_host='', src_ip='192.0.2.1')),
        ('ip', dict(ip='192.0.2.1', mac='aa-bb-cc-dd-ee-ff'),
         dict(src_ip='192.0.2.1', src_mac='AA:BB:CC:DD:EE:FF', src_host='192.0.2.1')),
        ('mac', dict(mac='aa-bb-cc-dd-ee-ff'), dict(src_mac='AA:BB:CC:DD:EE:FF', src_host='AA:BB:CC:DD:EE:FF')),
        ('missing', {}, {}),
        ('rewrite', dict(rewrite=True, raw=7), dict(src_hostname='7', src_host='7')),
    ]:
        add(f'appendix-host-{name}', host_body, inputs, expected, appendix=host_appendix)

    add('bool-call-and-field', '''
bad.hack_tracker.is_hacker = bool(null)
datafield1 = in_list([false], bad.hack_tracker.is_hacker)
bad.hack_tracker.is_hacker = null
datafield2 = bad.hack_tracker.is_hacker == null
bad.hack_tracker.is_hacker = []
datafield3 = in_list([true], bad.hack_tracker.is_hacker)
''', {}, dict(bad_hack_tracker_is_hacker=True, datafield1='true', datafield2='true', datafield3='false'))

    add('ip-and-bool-before-appendix', '''
src.ip = "web-01"
bad.hack_tracker.is_hacker = "false"
datafield1 = src.ip == null
datafield2 = in_list(["false"], bad.hack_tracker.is_hacker)
''', {}, dict(bad_hack_tracker_is_hacker=False, datafield1='true', datafield2='true',
              datafield3='true', datafield4='true'), appendix='''
datafield3 = src.ip == null
datafield4 = in_list([false], bad.hack_tracker.is_hacker)
''')

    add('ip-overwrite-and-appendix', '''
src.ip = 12
datafield1 = src.ip
src.ip = $host
if src.ip == null then src.hostname = $host endif
''', {'host': 'web-01', 'v6': 'fe80::1%eth0'},
        dict(datafield1='0.0.0.12', src_hostname='web-01', dst_ip='fe80::1', datafield2='fe80::1'),
        appendix='dst.ip = $v6\ndatafield2 = dst.ip')

    for name, addr, expected_ip in [
        ('ipv4', '192.0.2.1', {'src_ip': '192.0.2.1'}),
        ('ipv6', '2001:db8::1', {'dst_ip': '2001:db8::1'}),
        ('invalid', 'host', {}),
    ]:
        expected = dict(expected_ip, datafield1=str('src_ip' in expected_ip).lower(),
                        datafield2=str('dst_ip' in expected_ip).lower(), datafield3='true')
        if name != 'invalid':
            expected.update(src_mac='AA:BB:CC:DD:EE:FF', time='1970-01-01T00:01:00.000Z', numfield1=60)
        add(f'direct-casts-{name}', '''
src.ip = ipv4($addr)
datafield1 = in_list([$addr], src.ip)
dst.ip = ipv6($addr)
datafield2 = in_list([$addr], dst.ip)
src.mac = macaddr($mac)
datafield3 = in_list([$normalized_mac], src.mac)
time = datetime($date)
numfield1 = datetime_to_epoch(time)
''', dict(addr=addr, mac='bad' if name == 'invalid' else 'aa-bb-cc-dd-ee-ff',
          normalized_mac=expected.get('src_mac'), date='bad' if name == 'invalid' else expected['time']), expected)

    for i, mac in enumerate(['bad', 'aa-bb-cc-dd-ee-ff']):
        expected = dict(reason='corrected') if i == 0 else dict(src_mac='AA:BB:CC:DD:EE:FF')
        add(f'mac-{i}', '''
src.mac = $kv["smac"]
if src.mac == null then submessage("JSON", "app_field_correction", "{}") endif
subformula "app_field_correction"
    JSON = ""
    reason = "corrected"
endsubformula
''', {'kv': {'smac': mac}}, expected)

    for append in (False, True):
        for i, (value, utc, epoch) in enumerate([
            ('2024-03-05T10:11:12+03:00', '2024-03-05T07:11:12.000Z', 1709622672),
            ('2024-03-05 10:11:12', '2024-03-05T07:11:12.000Z', 1709622672),
            ('1970-01-01 01:00:00', '1969-12-31T22:00:00.000Z', -7200),
            ('invalid', None, None),
        ]):
            expected = {'reason': 'null' if utc is None else 'timestamp'}
            if epoch is not None:
                expected['numfield1'] = epoch
                if epoch >= 0 or not append:
                    expected.update(time=utc, start_time=utc)
            if append:
                expected['action'] = 'appendix'
            add(f'date-{i}-appendix-{append}', '''
time = $date
start_time = time
numfield1 = datetime_to_epoch(start_time)
reason = if time == null then "null" else "timestamp" endif
''', {'date': value}, expected, 'action = "appendix"' if append else None)

    (tmp_path / 'cases.json').write_text(json.dumps(cases))
    checker = build_checker(Path(os.environ['MPSIEM_RUST_ROOT']), tmp_path)
    result = subprocess.run([checker, tmp_path], env={**os.environ, 'TZ': 'Europe/Moscow'})
    assert result.returncode == 0, (tmp_path / 'comparison.json').read_text()
