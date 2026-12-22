use log::{Level, LevelFilter, Log, Metadata, Record};
use mpsiem::normalizer::{self, Config};
use serde_json::{json, Value};
use std::sync::Mutex;
use std::{fs, path::Path};
struct Capture(Mutex<Vec<String>>);
static LOG: Capture = Capture(Mutex::new(Vec::new()));
impl Log for Capture {
    fn enabled(&self, m: &Metadata) -> bool {
        m.level() <= Level::Warn
    }
    fn log(&self, r: &Record) {
        if self.enabled(r.metadata()) {
            self.0
                .lock()
                .unwrap()
                .push(format!("{}: {}", r.level(), r.args()));
        }
    }
    fn flush(&self) {}
}

fn main() {
    log::set_logger(&LOG).unwrap();
    log::set_max_level(LevelFilter::Warn);
    let args: Vec<_> = std::env::args().collect();
    let root = Path::new(&args[1]);
    let cases: Value =
        serde_json::from_str(&fs::read_to_string(root.join("cases.json")).unwrap()).unwrap();
    let config = Config {
        body_field: "message".into(),
        mime_type_field: "mime".into(),
        tag_on_normalizer_failure: "failure".into(),
        tag_on_unparsed: "unparsed".into(),
    };
    let mut failures = Vec::new();
    let mut total = 0;
    for row in cases.as_array().unwrap() {
        let before = LOG.0.lock().unwrap().len();
        let file = root.join(row["yaml_file"].as_str().unwrap());
        let normalizer = match normalizer::from_yaml(file.to_str().unwrap(), &config, true) {
            Ok(v) => v,
            Err(e) => {
                failures.push(json!({"name":row["name"],"load_error":format!("{e:?}")}));
                continue;
            }
        };
        let input = [
            ("mime".into(), row["mime"].as_str().unwrap().into()),
            ("message".into(), row["raw"].as_str().unwrap().into()),
        ]
        .into_iter()
        .collect();
        let output = normalizer.normalize_raw_events(vec![input]);
        total += 1;
        if output.len() != 1 {
            failures.push(json!({"name":row["name"],"event_count":output.len()}));
            continue;
        }
        let actual = serde_json::to_value(&output[0]).unwrap();
        let messages = LOG.0.lock().unwrap()[before..].to_vec();
        if !messages.is_empty() {
            failures.push(json!({"name":row["name"],"warning_error_logs":messages}));
        }
        if actual != row["expected"] {
            let mut fields = Vec::new();
            for (field, probes) in row["fields"].as_object().unwrap() {
                if actual.get(field) != row["expected"].get(field) {
                    let actual_parts: Vec<_> = actual[field]
                        .as_str()
                        .unwrap_or("")
                        .split('|')
                        .filter(|s| !s.is_empty())
                        .collect();
                    let expected_parts: Vec<_> = row["expected"][field]
                        .as_str()
                        .unwrap_or("")
                        .split('|')
                        .filter(|s| !s.is_empty())
                        .collect();
                    for (i, probe) in probes.as_array().unwrap().iter().enumerate() {
                        if actual_parts.get(i) != expected_parts.get(i) {
                            fields.push(json!({"probe":probe,"actual":actual_parts.get(i),"expected":expected_parts.get(i)}));
                        }
                    }
                }
            }
            failures.push(json!({"name":row["name"],"actual":actual,"expected":row["expected"],"differences":fields}));
        }
    }
    fs::write(
        root.join("comparison.json"),
        serde_json::to_string_pretty(&json!({"total":total,"failures":failures})).unwrap(),
    )
    .unwrap();
    println!(
        "Compared {total} full events; {} mismatches",
        failures.len()
    );
    if !failures.is_empty() {
        std::process::exit(1);
    }
}
