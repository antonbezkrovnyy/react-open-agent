"""Structural family grouping: determinism, conservatism, batching."""

from pathlib import Path

from pipeline_runner.corpus import line_signature, load_corpus


def test_signature_is_deterministic_and_stable():
    raw = "<182>Sep  9 15:19:26 demo-host audispd: node=10.0.0.1 type=PATH msg=audit(1:2): x=1"
    assert line_signature(raw) == line_signature(" " + raw + "\n")
    assert line_signature("") == "empty"


def test_same_shape_lines_share_family_and_different_keys_split():
    path_line = "<182>Sep  9 15:19:26 demo-host audispd: type=PATH item=/bin/x nametype=NORMAL"
    syscall_line = "<182>Sep  9 15:19:27 demo-host audispd: type=SYSCALL syscall=execve success=yes"
    other_tag = "<14>Feb  1 16:39:18 fw1 RT_FLOW: RT_FLOW_SESSION_DENY: deny 1.2.3.4"
    csv_line = "<14>Apr  1 06:16:35 pa-1 1,2023/04/01 06:16:35,TRAFFIC,drop,2560,field,field,field,field"
    plain_line = "<13>Jan  1 00:00:00 host just a plain message"
    signatures = {line_signature(raw) for raw in (path_line, syscall_line, other_tag, csv_line, plain_line)}
    assert line_signature(path_line) != line_signature(syscall_line)  # разные key-наборы — разные семейства
    assert line_signature(path_line) != line_signature(other_tag)
    assert line_signature(csv_line) != line_signature(plain_line)
    assert len(signatures) == 5


def test_unknown_line_gets_its_own_family():
    weird = "%%totally-unknown-format%%"
    other = "%%another-unknown%%"
    assert line_signature(weird) != line_signature(other)


def test_load_corpus_groups_and_batches(tmp_path: Path):
    file = tmp_path / "sample.log"
    lines = [f"<13>Jan  1 00:00:0{i} host appA: type=A x={i}" for i in range(5)]
    lines += ["<13>Jan  1 00:00:09 host appB: type=B y=1"]
    file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    corpus = load_corpus(file)
    assert len(corpus.lines) == 6
    # Малые файлы (< SMALL_FILE_LINES) группируются coarse — по конверту (host, tag).
    assert len(corpus.families) == 2
    family_lines = corpus.family_lines(corpus.families[0])
    assert len(family_lines) == 5
    batches = corpus.batches(corpus.families[0], batch_size=3)
    assert [len(batch) for batch in batches] == [3, 2]
    assert all(line.number <= 5 for batch in batches for line in batch)


def test_blank_lines_are_skipped(tmp_path: Path):
    file = tmp_path / "blank.log"
    file.write_text("\n\n<13>Jan  1 00:00:00 host app: type=A x=1\n\n", encoding="utf-8")
    corpus = load_corpus(file)
    assert len(corpus.lines) == 1
