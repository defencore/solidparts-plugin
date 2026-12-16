//! Nominal catalog constraints and direct assembly specifications.
//! No geometry rebuild or design access is needed for either query.
use super::{damaged, frames, index, invalid, page, text, unpack, Result, ENGINEERING};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

type Family = (String, String, String); // ID, title, category
type Size = (usize, String, bool); // family index, size ID, editable model
type Columns = BTreeMap<String, BTreeMap<String, Vec<usize>>>;
const SELECTION: &[u8] = include_bytes!("../../build/selection.zst");

enum Filter<'a> {
    Exact(&'a str),
    Range { unit: &'a str, min: f64, max: f64 },
}

impl<'a> Filter<'a> {
    fn parse(value: &'a Value) -> Result<Self> {
        let error = || {
            invalid("filters", "Use exact catalog text or an inclusive min/max range with unit mm, deg, count or ratio.")
        };
        if let Some(s) = value.as_str().map(str::trim).filter(|s| !s.is_empty()) {
            return Ok(Self::Exact(s));
        }
        let fields = value.as_object().ok_or_else(error)?;
        if fields
            .keys()
            .any(|k| !matches!(k.as_str(), "min" | "max" | "unit"))
            || !(fields.contains_key("min") || fields.contains_key("max"))
        {
            return Err(error());
        }
        let unit = value["unit"]
            .as_str()
            .filter(|u| matches!(*u, "mm" | "deg" | "count" | "ratio"))
            .ok_or_else(error)?;
        let bound = |key: &str, default: f64| {
            fields
                .get(key)
                .map_or(Some(default), Value::as_f64)
                .ok_or_else(error)
        };
        let min = bound("min", f64::NEG_INFINITY)?;
        let max = bound("max", f64::INFINITY)?;
        if min > max {
            return Err(invalid("filters", "Minimum exceeds maximum."));
        }
        Ok(Self::Range { unit, min, max })
    }

    fn accepts(&self, value: &str) -> bool {
        let value = value.trim();
        match *self {
            // Preserve case in technical designations such as H7 and h7.
            Self::Exact(s) => s == value,
            Self::Range { unit, min, max } => {
                // Do not parse a leading number from a tolerance, a thread,
                // a compound dimension or a descriptive sentence.
                let scalar = match unit {
                    "mm" => value.strip_suffix("mm"),
                    "deg" => value.strip_suffix('°'),
                    "ratio" => value.strip_suffix(":1"),
                    "count" => Some(value),
                    _ => None,
                };
                scalar
                    .and_then(|v| v.trim().parse::<f64>().ok())
                    .is_some_and(|n| n.is_finite() && n >= min && n <= max)
            }
        }
    }
}

pub(crate) fn selection(params: &Value) -> Result<Value> {
    let filters = params["filters"]
        .as_object()
        .filter(|m| (1..=12).contains(&m.len()))
        .ok_or_else(|| {
            invalid(
                "filters",
                "Specify 1 to 12 dimension or specification labels from solidparts.sizes.",
            )
        })?;
    let part = text(params, "part")?;
    let category = text(params, "category")?;
    let editable = params
        .get("editable")
        .map(|v| {
            v.as_bool()
                .ok_or_else(|| invalid("editable", "Expected true or false."))
        })
        .transpose()?;
    let (families, sizes, columns): (Vec<Family>, Vec<Size>, Columns) =
        serde_json::from_slice(&index("selection.json", SELECTION)?).map_err(|_| damaged())?;
    if !part.is_empty() && !families.iter().any(|row| row.0 == part) {
        return Err(invalid("part", "Unknown component."));
    }
    // Intersect by size row, never by family. Preserve the exact catalog text
    // as evidence for each match, even when a numeric range was requested.
    let mut seen = BTreeSet::new();
    let mut results = Vec::new();
    for (label, constraint) in filters {
        let key = label.trim().to_lowercase();
        if !seen.insert(key.clone()) {
            return Err(invalid("filters", "Duplicate field name."));
        }
        let column = columns.get(&key).ok_or_else(|| {
            let message = format!(
                "Unknown field {label}. Use labels from solidparts.sizes options, specs or seat."
            );
            invalid("filters", &message)
        })?;
        let test = Filter::parse(constraint)?;
        let mut matches = vec![None; sizes.len()];
        for (value, rows) in column {
            if test.accepts(value) {
                for &n in rows {
                    *matches.get_mut(n).ok_or_else(damaged)? = Some(value.as_str());
                }
            }
        }
        results.push((label, matches));
    }
    let mut rows = Vec::new();
    for (n, (family, size, is_editable)) in sizes.iter().enumerate() {
        let (id, name, path) = families.get(*family).ok_or_else(damaged)?;
        if (!part.is_empty() && part != id)
            || !crate::live::matches(path, category)
            || editable.is_some_and(|v| v != *is_editable)
            || results.iter().any(|(_, v)| v[n].is_none())
        {
            continue;
        }
        rows.push((n, id, name, size, is_editable));
    }
    super::page_with(params, rows, |(n, id, name, size, is_editable)| {
        let mut matched = json!({});
        for (key, values) in &results {
            matched[*key] = json!(values[n]);
        }
        json!({"part":id,"name":name,"size":size,"editable":is_editable,"matched":matched})
    })
}

// Use the same evenly spaced, piecewise linear keyframes as the catalog
// viewer. This is a nominal trajectory, not a host measurement.
fn pose(operation: &Value, cycle: &Value) -> Result<Value> {
    let percent = cycle
        .as_f64()
        .filter(|n| (0.0..=100.0).contains(n))
        .ok_or_else(|| invalid("cycle", "Specify a cycle percentage from 0 through 100."))?;
    let phases = operation["phases"]
        .as_array()
        .filter(|p| !p.is_empty())
        .ok_or_else(|| invalid("cycle", "No catalog trajectory for this family."))?;
    let step = percent / 100. * phases.len() as f64;
    let i = (step as usize).min(phases.len() - 1);
    let mut axes = Vec::new();
    for axis in operation["axes"].as_array().ok_or_else(damaged)? {
        let points = axis["values"]
            .as_array()
            .filter(|v| v.len() == phases.len() + 1)
            .ok_or_else(damaged)?;
        let a = points[i].as_f64().ok_or_else(damaged)?;
        let b = points[i + 1].as_f64().ok_or_else(damaged)?;
        let value = a + (b - a) * (step - i as f64);
        axes.push(json!({"key":axis["key"],"name":axis["name"],"unit":axis["unit"],"value":value}));
    }
    Ok(json!({"cycle":percent,"axes":axes}))
}

pub(crate) fn engineering(params: &Value) -> Result<Value> {
    let part = text(params, "part")?;
    if !crate::live::slug(part) || !crate::live::available(&crate::live::active()?, part) {
        return Err(invalid("part", "Expected a family ID."));
    }
    let supply = text(params, "supply")?;
    if !matches!(supply, "" | "buy" | "quote" | "make" | "build") {
        return Err(invalid("supply", "Choose buy, quote, make or build."));
    }
    let mut info: Value =
        if let Some(bytes) = crate::live::catalog_file(&format!("engineering-{part}.json"))? {
            serde_json::from_slice(&bytes).map_err(|_| damaged())?
        } else {
            unpack(ENGINEERING, frames(part)?.2)?
                .get_mut(part)
                .ok_or_else(damaged)?
                .take()
        };
    if let Some(cycle) = params.get("cycle") {
        let predicted = pose(&info["operation"], cycle)?;
        // A single pose replaces the potentially long list of all keyframes.
        let fields = info.as_object_mut().ok_or_else(damaged)?;
        fields.remove("operation");
        fields.insert("nominal_pose".into(), predicted);
    }
    let fields = info.as_object_mut().ok_or_else(damaged)?;
    let mut lines = match fields.remove("bom") {
        Some(Value::Array(lines)) => lines,
        None => Vec::new(),
        _ => return Err(damaged()),
    };
    fields.insert("part".into(), json!(part));
    fields.insert("bom_lines".into(), json!(lines.len()));
    if !supply.is_empty() {
        lines.retain(|line| line["supply"] == supply);
    }
    let mut response = page(params, lines)?;
    response.as_object_mut().ok_or_else(damaged)?.append(fields);
    Ok(response)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn nominal_ranges_respect_units_and_reject_partial_numbers() {
        for (unit, text) in [
            ("deg", "8°"),
            ("ratio", "8:1"),
            ("mm", "8.0 mm"),
            ("count", "8"),
        ] {
            let value = json!({"unit":unit,"min":8,"max":8});
            let rule = Filter::parse(&value).unwrap();
            assert!(rule.accepts(text));
            for bad in [
                "8 cm",
                "8 ±0.2 mm",
                "M8",
                "8 mm deep",
                "8×10 mm",
                "8:10",
                "9",
            ] {
                assert!(!rule.accepts(bad));
            }
        }
        for bad in [
            json!({}),
            json!({"unit":"mm","min":9,"max":8}),
            json!({"min":8}),
            json!(8),
            json!({"unit":"mm","max":10,"minm":9}),
        ] {
            assert!(Filter::parse(&bad).is_err());
        }
        assert!(!Filter::Exact("H7").accepts("h7"));
    }

    #[test]
    fn match_requires_all_fields_on_one_size() {
        let mut filter = json!({"part":"ball-bearing","filters":{"bore":"8 mm","Outside diameter":{"unit":"mm","max":22},"Width":"7 mm"}});
        let rows = selection(&filter).unwrap();
        assert!(rows["items"]
            .as_array()
            .unwrap()
            .iter()
            .any(|r| r["size"] == "608" && r["matched"]["Outside diameter"] == "22 mm"));
        filter["filters"]["Width"] = json!("100 mm");
        assert_eq!(selection(&filter).unwrap()["total"], 0);
        filter["filters"]["Unknown"] = json!("8 mm");
        assert!(selection(&filter).is_err());
    }

    #[test]
    fn pose_interpolates_and_rejects_unavailable_motion() {
        let trajectory = json!({"phases":["open","close"],"axes":[{"values":[0,10,-2]}]});
        for (cycle, value) in [(0, 0.), (25, 5.), (50, 10.), (75, 4.), (100, -2.)] {
            assert_eq!(
                pose(&trajectory, &json!(cycle)).unwrap()["axes"][0]["value"],
                value
            );
        }
        assert!(pose(&trajectory, &json!(-1)).is_err());
        assert!(pose(&trajectory, &json!(101)).is_err());
        assert!(pose(&Value::Null, &json!(0)).is_err());
    }

    #[test]
    fn engineering_lists_direct_components_and_poses() {
        let result = engineering(&json!({"part":"rack-grip","limit":1})).unwrap();
        assert_eq!(result["next_offset"], 1);
        assert_eq!(result["operation"]["axes"][0]["unit"], "mm");
        assert_eq!(result["items"][0]["part"], "grip-mhw2-20d1");
        assert_eq!(result["items"][0]["supply"], "buy");
        assert_eq!(
            engineering(&json!({"part":"flat-washer"})).unwrap()["total"],
            0
        );
        assert!(engineering(&json!({"part":"../bad"})).is_err());
    }
}
