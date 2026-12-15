//! SolidParts runs entirely inside SolidCraft's command sandbox.
#![cfg(any(target_arch = "wasm32", test))]

use craft::plugin::types::{FieldFailure, PluginError};
use serde_json::{json, Value};

wit_bindgen::generate!({
    world: "command-dialog-plugin",
    path: "wit",
});

mod editable;
mod live;
mod looks;
mod search;
#[cfg(target_arch = "wasm32")]
use search::{search, sizes};

const INDEX: &str = include_str!("../build/index.json");
const RECORDS: &[u8] = include_bytes!("../build/records.bin");
const MODELS: &[u8] = include_bytes!("../build/models.bin");

#[cfg(target_arch = "wasm32")]
struct SolidParts;

type Result<T> = std::result::Result<T, PluginError>;

fn invalid(field: &str, reason: &str) -> PluginError {
    PluginError::InvalidInput(FieldFailure {
        field: field.into(),
        reason: reason.into(),
    })
}

fn damaged() -> PluginError {
    PluginError::Unsupported("Cannot read this model. Reinstall SolidParts from GitHub.".into())
}

fn parse(text: &str) -> Result<Value> {
    serde_json::from_str(text).map_err(|_| invalid("params", "Expected a JSON object."))
}

fn offset(number: &Value) -> Result<usize> {
    number
        .as_u64()
        .and_then(|n| n.try_into().ok())
        .ok_or_else(damaged)
}

fn record(range: &Value) -> Result<Value> {
    let bytes = RECORDS
        .get(offset(&range[0])?..offset(&range[1])?)
        .ok_or_else(damaged)?;
    serde_json::from_slice(bytes).map_err(|_| damaged())
}

fn family(params: &Value) -> Result<Value> {
    let index = parse(INDEX)?;
    let id = params[live::part_field(params)]
        .as_str()
        .ok_or_else(|| invalid("part", "Choose a component."))?;
    record(
        index
            .get(id)
            .ok_or_else(|| invalid("part", "Unknown component."))?,
    )
}

fn variant<'a>(item: &'a Value, params: &'a Value) -> Result<(&'a str, Value)> {
    let size = params["size"]
        .as_str()
        .or_else(|| item["choices"][0]["const"].as_str())
        .ok_or_else(damaged)?;
    let range = item["variants"]
        .get(size)
        .ok_or_else(|| invalid("size", "Choose a size for this component."))?;
    Ok((size, record(range)?))
}

fn dialog(params: &Value) -> Result<Value> {
    let state = live::active()?;
    let mut fields = live::picker(params, &state)?;
    let mut params = params.clone();
    if params[live::part_field(&params)] == "__new"
        && params["fresh"].as_str().unwrap_or_default().is_empty()
    {
        params["fresh"] = fields["fresh"]["default"].clone();
    }
    let key = live::id(&params, &state)?;
    let (choices, selected) = if let Some(row) = state["changes"].get(key) {
        live::changed(row, &params)?
    } else {
        let item = family(&params)?;
        (
            item["choices"].clone(),
            variant(&item, &params).ok().map(|(_, v)| v),
        )
    };
    fields["size"] = json!({"choices":choices, "default":choices[0]["const"]});
    let Some(selected) = selected else {
        fields["size"]["hint"] = json!("Choose a size for this part.");
        return Ok(fields);
    };
    let modes: Vec<_> = ["model", "kit", "tool"]
        .into_iter()
        .filter(|key| !selected[*key].is_null())
        .collect();
    fields["mode"] = json!({"choices": modes, "visible": modes.len() > 1});
    let mode = params["mode"].as_str().unwrap_or("model");
    if !has_mode(&selected["editable_modes"], mode) {
        fields["method"] =
            json!({"choices":["snapshot"],"default":"snapshot","hint":"Fixed geometry only."});
    } else if params["method"] == "snapshot" {
        fields["method"] = json!({"hint":"No editable dimensions."});
    } else if has_mode(&selected["assembly_modes"], mode) {
        fields["method"] = json!({"hint":"Includes placements, without motion joints."});
    }
    if params["details"] == true {
        let specs = selected["specs"].as_str().unwrap_or_default();
        let fit = selected["fit"].as_str().unwrap_or_default();
        let hint = [specs, fit]
            .into_iter()
            .filter(|v| !v.is_empty())
            .collect::<Vec<_>>()
            .join(" · ");
        fields["details"] = json!({"hint": if hint.is_empty() {"See SolidParts for the latest specifications."} else {&hint}});
    }
    Ok(fields)
}

fn has_mode(list: &Value, mode: &str) -> bool {
    list.as_array()
        .is_some_and(|modes| modes.iter().any(|m| m == mode))
}

#[cfg(target_arch = "wasm32")]
fn command(id: &str, args: &Value) -> Result<Value> {
    parse(&craft::plugin::commands::run(id, &args.to_string())?)
}

fn document(location: &Value) -> Result<String> {
    // Each Zstandard frame holds a small group of similar designs. Only decompress
    // the selected block, never the entire library.
    let start = offset(&location[0])?;
    let end = start
        .checked_add(offset(&location[1])?)
        .ok_or_else(damaged)?;
    let compressed = MODELS.get(start..end).ok_or_else(damaged)?;
    let mut bytes = Vec::with_capacity(4 * 1024 * 1024);
    ruzstd::decoding::FrameDecoder::new()
        .decode_all_to_vec(compressed, &mut bytes)
        .map_err(|_| damaged())?;
    let from = offset(&location[2])?;
    let to = from
        .checked_add(offset(&location[3])?)
        .ok_or_else(damaged)?;
    let text =
        std::str::from_utf8(bytes.get(from..to).ok_or_else(damaged)?).map_err(|_| damaged())?;
    Ok(text.to_owned())
}

fn placement(params: &Value, args: &mut Value) {
    if params["position"] != true {
        return;
    }
    args["translate"] = json!(["x", "y", "z"].map(|k| params[k].as_f64().unwrap_or(0.0)));
    let degrees = params["angle"].as_f64().unwrap_or(0.0);
    if degrees != 0.0 {
        args["axis"] = match params["axis"].as_str() {
            Some("X") => json!([1, 0, 0]),
            Some("Y") => json!([0, 1, 0]),
            _ => json!([0, 0, 1]),
        };
        args["angle"] = json!(degrees.to_radians());
    }
}

#[cfg(target_arch = "wasm32")]
fn insert(params: &Value) -> Result<Value> {
    let state = live::active()?;
    let part = live::id(params, &state)?;
    let category = params["category"].as_str().unwrap_or("all");
    let (size, selected) = if let Some(rows) = live::rows(&state, part)? {
        let key = params["size"]
            .as_str()
            .or_else(|| rows.first()?[0]["id"].as_str())
            .ok_or_else(damaged)?;
        let row = rows
            .iter()
            .find(|row| row[0]["id"] == key)
            .ok_or_else(|| invalid("size", "Choose a size for this part."))?;
        (key.to_owned(), row[1].clone())
    } else {
        let item = family(params)?;
        let (size, selected) = variant(&item, params)?;
        (size.to_owned(), selected)
    };
    if !live::matches(selected["category"].as_str().unwrap_or_default(), category) {
        return Err(invalid("part", "Part is not in the selected category."));
    }
    let mode = params["mode"].as_str().unwrap_or("model");
    let suffix = match mode {
        "model" => "",
        "kit" => " + mounting tool",
        "tool" => " · mounting tool",
        _ => return Err(invalid("mode", "Unknown insertion mode.")),
    };
    if selected[mode].is_null() {
        return Err(invalid("mode", "No matching mounting tool for this size."));
    }
    let name = format!("{}{suffix}", selected["name"].as_str().ok_or_else(damaged)?);
    let raw = if let Some(rev) = state["revision"].as_str() {
        live::model(rev, &selected[mode])?
    } else {
        document(&selected[mode])?
    };
    let editable = params["method"] != "snapshot" && has_mode(&selected["editable_modes"], mode);
    let reply = if editable {
        editable::insert(&mut parse(&raw)?, &name, params)?
    } else {
        let mut args = json!({"name": name, "structure": true, "document": raw});
        placement(params, &mut args);
        command("component.insert_design", &args)?
    };
    if params["fit"] != false {
        craft::plugin::commands::run("view.fit", "{}")?;
    }
    Ok(json!({
        "part": part, "size": size, "mode": mode,
        "source_url": selected["source_url"], "assembly": has_mode(&selected["assembly_modes"], mode),
        "component": reply["component"], "name": reply["name"], "occurrence": reply["occurrence"],
        "editable": editable, "parameters": reply["parameters"], "features": reply["features"],
        "bodies": reply["created_bodies"], "warnings": reply["warnings"]
    }))
}

#[cfg(target_arch = "wasm32")]
impl exports::craft::plugin::dialog_provider::Guest for SolidParts {
    fn update_fields(_: String, values: String) -> Result<String> {
        Ok(dialog(&parse(&values)?)?.to_string())
    }
}

#[cfg(target_arch = "wasm32")]
impl exports::craft::plugin::entry::Guest for SolidParts {
    fn execute(entry: String, params: String) -> Result<String> {
        let params = parse(&params)?;
        let result = match entry.as_str() {
            "pick" | "insert" => insert(&params),
            "status" => live::status(),
            "refresh" => live::refresh(&params),
            "search" => search(&params),
            "sizes" => sizes(&params),
            _ => Err(invalid("entry", "Unknown command.")),
        }?;
        Ok(result.to_string())
    }
}

#[cfg(target_arch = "wasm32")]
export!(SolidParts);

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dialogs_cover_all_families_and_show_the_right_modes() {
        let index = parse(INDEX).unwrap();
        for (key, range) in index.as_object().unwrap() {
            let item = record(range).unwrap();
            let params = json!({"part": key, "details": true});
            let fields = dialog(&params).unwrap();
            let sizes = fields["size"]["choices"].as_array().unwrap();
            assert!(!sizes.is_empty() && sizes.len() <= 256, "{key}");
            assert_eq!(sizes.len(), item["variants"].as_object().unwrap().len());
            assert_eq!(fields["size"]["default"], sizes[0]["const"]);
            for entry in sizes {
                let title = entry["title"].as_str().unwrap();
                assert!(!title.trim().is_empty() && title.chars().count() <= 256);
                let id = entry["const"].as_str().unwrap();
                let v = record(&item["variants"][id]).unwrap();
                assert!(v["model"].is_array());
                assert!(
                    v["specs"].as_str().unwrap().len() + v["fit"].as_str().unwrap().len() + 4
                        <= 1024
                );
            }
        }
        let screw =
            dialog(&json!({"part":"socket-head-cap","size":"m6-20", "details":true})).unwrap();
        assert_eq!(screw["mode"]["choices"], json!(["model", "kit", "tool"]));
        assert!(screw["details"]["hint"].as_str().unwrap().contains("Pitch"));
        let bearing = dialog(&json!({"part":"ball-bearing"})).unwrap();
        assert_eq!(bearing["mode"]["choices"], json!(["model", "tool"]));
        let gear = dialog(&json!({"part":"spur-gear"})).unwrap();
        assert_eq!(gear["mode"]["visible"], false);
        assert!(bearing.get("details").is_none());
    }

    #[test]
    fn stale_size_and_broken_offsets_are_never_silently_substituted() {
        let params = json!({"part":"flat-washer","size":"missing"});
        let fields = dialog(&params).unwrap();
        assert!(fields["size"]["hint"].is_string());
        assert!(variant(&family(&params).unwrap(), &params).is_err());
        assert!(family(&json!({"part":"missing"})).is_err());
        assert!(document(&json!([0, MODELS.len() + 1, 0, 1])).is_err());
    }

    #[test]
    fn placement_is_explicit_and_in_native_units() {
        let mut result = json!({});
        placement(&json!({"x":-150, "angle":90}), &mut result);
        assert_eq!(result, json!({}));
        placement(
            &json!({"position":true, "axis":"Y", "x":12.5,"z":-2,"angle":90}),
            &mut result,
        );
        assert_eq!(result["translate"], json!([12.5, 0.0, -2.0]));
        assert_eq!(result["axis"], json!([0, 1, 0]));
        assert_eq!(result["angle"], std::f64::consts::FRAC_PI_2);
    }
}
