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
mod parameters;
mod search;
#[cfg(target_arch = "wasm32")]
use search::{search, sizes};

const INDEX: &[(&str, std::ops::Range<usize>)] = include!("../build/index.rs");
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

#[cfg(target_arch = "wasm32")]
fn parse(text: &str) -> Result<Value> {
    serde_json::from_str(text).map_err(|_| invalid("params", "Expected a JSON object."))
}

fn offset(number: &Value) -> Result<usize> {
    number
        .as_u64()
        .and_then(|n| n.try_into().ok())
        .ok_or_else(damaged)
}

fn decompress(bytes: &[u8], size: usize) -> Result<Vec<u8>> {
    let mut output = Vec::with_capacity(size);
    ruzstd::decoding::FrameDecoder::new()
        .decode_all_to_vec(bytes, &mut output)
        .map_err(|_| damaged())?;
    Ok(output)
}

fn record(range: &Value) -> Result<Value> {
    read_record(offset(&range[0])?..offset(&range[1])?)
}

fn read_record(range: std::ops::Range<usize>) -> Result<Value> {
    let bytes = RECORDS.get(range).ok_or_else(damaged)?;
    serde_json::from_slice(bytes).map_err(|_| damaged())
}

fn family(params: &Value) -> Result<Value> {
    let id = params[live::part_field(params)]
        .as_str()
        .ok_or_else(|| invalid("part", "Choose a component."))?;
    let index = INDEX
        .binary_search_by_key(&id, |(key, _)| *key)
        .map_err(|_| invalid("part", "Unknown component."))?;
    read_record(INDEX[index].1.clone())
}

fn source_url(part: &str, size: &str) -> Value {
    json!(format!("https://solidparts.io/#part={part}&size={size}"))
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

// The host discards the entire dialog patch if a hint exceeds 1024 bytes.
// Keep complete fields on screen and retain the full data for MCP.
fn specs_hint(selected: &Value) -> String {
    let mut hint = ["specs", "fit"]
        .iter()
        .filter_map(|key| selected[*key].as_str())
        .filter(|s| !s.is_empty())
        .collect::<Vec<_>>()
        .join(" · ");
    if hint.is_empty() {
        return "See SolidParts for the latest specifications.".into();
    }
    if hint.len() > 1024 {
        const MORE: &str = "… Full specifications at solidparts.io.";
        let end = hint
            .match_indices(" · ")
            .take_while(|(pos, _)| pos + MORE.len() <= 1024)
            .last()
            .map_or(0, |(pos, _)| pos);
        hint.truncate(end);
        hint.push_str(MORE);
    }
    hint
}

fn dialog(params: &Value) -> Result<Value> {
    let state = live::active()?;
    let mut fields = live::picker(params, &state)?;
    let mut params = params.clone();
    let field = live::part_field(&params);
    if fields[field]["choices"]
        .as_array()
        .is_some_and(Vec::is_empty)
    {
        return Ok(fields);
    }
    // Compute the dependent size list for the same fallback the host will
    // show. Never substitute defaults in insert or other scripted commands.
    if let Some(default) = fields[field].get("default") {
        let field = field.to_owned();
        params[field] = default.clone();
    }
    if let Some(choices) = fields["fresh"]["choices"].as_array() {
        if !choices.iter().any(|c| c["const"] == params["fresh"]) {
            params["fresh"] = fields["fresh"]["default"].clone();
        }
    }
    let key = live::id(&params, &state)?;
    let (choices, selected) = if let Some(row) = state["changes"].get(key) {
        live::changed(row, &params)?
    } else {
        let mut item = family(&params)?;
        let selected = variant(&item, &params).ok().map(|(_, v)| v);
        (item["choices"].take(), selected)
    };
    fields["size"] = json!({"default":choices[0]["const"]});
    fields["size"]["choices"] = choices;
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
        fields["method"] = json!({"hint":"Includes placements and native joints."});
    }
    if params["details"] == true {
        fields["details"] = json!({"hint": specs_hint(&selected)});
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
fn model(params: &Value, inspect: bool) -> Result<Value> {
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
        let (size, mut selected) = variant(&item, params)?;
        let title = item["choices"]
            .as_array()
            .ok_or_else(damaged)?
            .iter()
            .find(|s| s["const"] == size)
            .and_then(|s| s["title"].as_str())
            .ok_or_else(damaged)?;
        let name = item["name"].as_str().ok_or_else(damaged)?;
        selected["name"] = json!(format!("{name} · {title}"));
        selected["category"] = item["category"].clone();
        selected["source_url"] = source_url(part, size);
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
    let mut identity = json!({
        "part": part, "size": size, "mode": mode, "editable": editable,
        "assembly": has_mode(&selected["assembly_modes"], mode)
    });
    if inspect {
        identity["name"] = json!(name);
        identity["source_url"] = selected["source_url"].clone();
        identity["specs"] = selected["specs"].clone();
        identity["fit"] = selected["fit"].clone();
        let doc = parse(&raw)?;
        identity["parameters"] = json!(parameters::describe(&doc, editable)?);
        if editable && identity["assembly"] == true {
            identity["joints"] = editable::describe_joints(&doc);
        }
        return Ok(identity);
    }
    let reply = if editable {
        let mut doc = parse(&raw)?;
        let fields = parameters::describe(&doc, true)?;
        let reply = editable::insert(&mut doc, &name, params)?;
        parameters::bind(&mut identity, &fields, &reply)?;
        if identity["assembly"] == true {
            identity["joints"] = reply["joints"].clone();
        }
        reply
    } else {
        if params["require_editable"] == true || params.get("changes").is_some() {
            return Err(invalid("method", "This selection would insert fixed geometry. Choose an editable size and mode with method auto."));
        }
        let mut args = json!({"name": name, "structure": true, "document": raw});
        placement(params, &mut args);
        command("component.insert_design", &args)?
    };
    let component = reply["component"].as_u64().ok_or_else(damaged)?;
    parameters::remember(component, &identity)?;
    if let Some(changes) = params.get("changes") {
        parameters::change(component, &identity, changes)?;
    }
    if params["fit"] != false {
        craft::plugin::commands::run("view.fit", "{}")?;
    }
    Ok(json!({
        "part": part, "size": size, "mode": mode,
        "source_url": selected["source_url"], "assembly": has_mode(&selected["assembly_modes"], mode),
        "component": reply["component"], "name": reply["name"], "occurrence": reply["occurrence"],
        "joints": reply["joints"], "editable": editable, "parameters": reply["parameters"], "features": reply["features"],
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
            "pick" | "insert" => model(&params, false),
            "describe" => model(&params, true),
            "instances" => parameters::instances(&params),
            "parameters" | "configure" => parameters::inspect(&params, entry == "configure"),
            "categories" => search::categories(&params),
            "status" => live::status(),
            "refresh" => live::refresh(&params),
            "search" => search(&params),
            "sizes" => sizes(&params),
            "match" => search::selection(&params),
            "engineering" => search::engineering(&params),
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
        for (key, range) in INDEX {
            let item = read_record(range.clone()).unwrap();
            let field = live::GROUPS
                .iter()
                .find(|(_, rows)| rows.iter().any(|(id, _)| id == key))
                .unwrap()
                .0;
            let params = json!({(field): key, "details": true});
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
                let hint = specs_hint(&v);
                assert!(hint.len() <= 1024 && !hint.chars().any(char::is_control));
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
    fn long_specs_fit_the_dialog_without_truncating_the_model_data() {
        let selected = json!({"specs":"Width 3 mm · Ø 8 mm", "fit":"Ø".repeat(600)});
        let hint = specs_hint(&selected);
        assert!(hint.starts_with("Width 3 mm · Ø 8 mm…"));
        assert!(hint.len() <= 1024);
        assert_eq!(selected["fit"], "Ø".repeat(600));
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
