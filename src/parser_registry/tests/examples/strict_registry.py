from parser_registry.services import runtime as registry_storage
from parser_registry.engine import build_snapshot, execute_parser
from parser_registry.domain import FieldSpec, ParserDefinition, RegistrySnapshot


IPV4 = r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?:\.(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}"
STRICT_PRI = r"^<(19[01]|1[0-8]\d|[1-9]?\d)>$"


def strict_atoms(snapshot: RegistrySnapshot):
    result = []
    for atom in snapshot.atoms:
        if atom.name == "SyslogPri":
            atom = atom.model_copy(update={
                "pattern": STRICT_PRI,
                "positive_examples": list(dict.fromkeys([*atom.positive_examples, "<0>", "<191>"])),
                "negative_examples": list(dict.fromkeys([*atom.negative_examples, "<192>", "<999>"])),
            })
        elif atom.name == "Ipv4Address":
            atom = atom.model_copy(update={"pattern": IPV4})
        elif atom.name == "AsaHostOrIp":
            atom = atom.model_copy(update={
                "pattern": atom.pattern.replace(r"[0-9]{1,3}(?:\.[0-9]{1,3}){3}", IPV4),
            })
        elif atom.name == "FwIpOrAny":
            atom = atom.model_copy(update={
                "pattern": atom.pattern.replace(r"\d{1,3}(?:\.\d{1,3}){3}", IPV4),
            })
        result.append(atom)
    return result


def strict_field(field: FieldSpec, parser: ParserDefinition, snapshot: RegistrySnapshot) -> FieldSpec:
    integer_names = {
        "pri", "severity", "msg_id", "asa_msg_id", "src_port", "dst_port",
        "hit_count", "hit_cnt", "interval", "interval_seconds", "icmp_type", "icmp_code",
    }
    field_type = field.type
    if field.name in integer_names:
        field_type = "integer"
    elif field.name == "timestamp":
        field_type = "timestamp"
    elif field.name == "ip" or field.name.endswith("_ip"):
        field_type = "ip"
    elif "hex" in field.name or field.name in {"code1", "code2"}:
        field_type = "hex"
    descriptions = {
        "msg_id": "Cisco message identifier, static for this parser variant",
        "asa_msg_id": "Cisco message identifier, static for this parser variant",
        "severity": "Severity from the message header",
        "host": "Hostname or host address when present",
        "timestamp": "Timestamp from the message envelope",
        "pri": "Syslog priority in range 0..191",
        "src_ip": "Source IP address",
        "dst_ip": "Destination IP address",
        "src_port": "Source port in range 0..65535",
        "dst_port": "Destination port in range 0..65535",
        "hit_count": "Access-list hit counter",
        "interval": "Hit interval in seconds",
    }
    category = field.category
    value = field.value
    if field.name in {"msg_id", "asa_msg_id"}:
        category = "static"
        first = parser.evidence[0]
        value = first.expected.get(field.name)
        if value is None:
            value = execute_parser(snapshot, parser, first.raw)["captures"][field.name]
    return field.model_copy(update={
        "category": category,
        "type": field_type,
        "value": value,
        "description": descriptions.get(field.name, field.description),
    })


def complete_expected(snapshot: RegistrySnapshot) -> RegistrySnapshot:
    parsers = []
    for parser in snapshot.parsers:
        evidence = []
        for case in parser.evidence:
            missing = [name for name in parser.required_fields if name not in case.expected]
            if missing:
                result = execute_parser(snapshot, parser, case.raw)
                if not result["ok"]:
                    raise ValueError(f"cannot_complete_expected:{parser.parser_id}:{result['error']}")
                case = case.model_copy(update={
                    "expected": {
                        **case.expected,
                        **{name: result["captures"][name] for name in missing},
                    },
                })
            evidence.append(case)
        parsers.append(parser.model_copy(update={"evidence": evidence}))
    return snapshot.model_copy(update={"parsers": parsers})


def main() -> None:
    active = registry_storage.load_active()
    snapshot = build_snapshot(
        active,
        atoms=strict_atoms(active),
        family_descriptions={
            "cisco_asa": "Cisco ASA and PIX access-list deny decisions",
            "cisco_firepower": "Cisco Firepower connection events with key-value payloads",
        },
    )
    snapshot = snapshot.model_copy(update={
        "parsers": [
            parser.model_copy(update={
                "record_schema": [strict_field(field, parser, snapshot) for field in parser.record_schema],
            })
            for parser in snapshot.parsers
        ],
    })
    snapshot = complete_expected(snapshot)
    saved = registry_storage.save_draft(snapshot)
    result = registry_storage.publish_draft(saved["draft_id"])
    if not result["ok"]:
        raise RuntimeError(result)
    print(result)
    print(registry_storage.counts())


if __name__ == "__main__":
    main()
