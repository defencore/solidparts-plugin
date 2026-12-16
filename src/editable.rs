//! Replay the selected configuration into a new, independently editable component.
//! Never copy document-global IDs, modify a preexisting parameter, or run catalog commands.
use super::{damaged, Result};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

mod joints;
#[cfg(target_arch = "wasm32")]
pub(super) use joints::describe as describe_joints;
mod rules;
mod structure;

type Names = BTreeMap<String, String>;
type Ids = BTreeMap<u64, u64>;

fn strings(v: &Value) -> impl Iterator<Item = &str> {
    v.as_array().into_iter().flatten().filter_map(Value::as_str)
}

fn identifier(c: char) -> bool {
    c.is_ascii_alphanumeric() || c == '_'
}

// A user can already have named a parameter or a body with this prefix.
fn free_prefix(component: u64, suggestions: &Value, tree: &Value) -> Result<String> {
    let parameters = suggestions["suggestions"]
        .as_array()
        .ok_or_else(damaged)?
        .iter()
        .filter_map(|p| p["text"].as_str());
    let bodies = tree["components"]
        .as_array()
        .ok_or_else(damaged)?
        .iter()
        .flat_map(|part| strings(&part["bodies"]));
    let base = format!("SP{component}_");
    let used: BTreeSet<_> = parameters
        .chain(bodies)
        .filter_map(|s| s.strip_prefix(&base))
        .map(|s| s.split('_').next().unwrap_or_default())
        .collect();
    if used.is_empty() {
        return Ok(base);
    }
    for i in 2.. {
        if !used.contains(i.to_string().as_str()) {
            return Ok(format!("{base}{i}_"));
        }
    }
    unreachable!()
}

// Replace complete identifiers only. In particular, ThreadLength is not Length.
fn rewrite(s: &str, names: &Names) -> String {
    let mut out = String::with_capacity(s.len());
    let mut start = 0;
    for (i, c) in s.char_indices() {
        if !identifier(c) {
            let token = &s[start..i];
            out.push_str(names.get(token).map_or(token, String::as_str));
            out.push(c);
            start = i + c.len_utf8();
        }
    }
    let token = &s[start..];
    out.push_str(names.get(token).map_or(token, String::as_str));
    out
}

fn parameters(doc: &Value, names: &Names) -> Result<Vec<Value>> {
    let mut pending: Vec<_> = doc["params"]
        .as_array()
        .ok_or_else(damaged)?
        .iter()
        .collect();
    let favorites: BTreeSet<_> = strings(&doc["favorites"]).collect();
    let mut ordered = Vec::new();
    while !pending.is_empty() {
        let at = pending
            .iter()
            .position(|p| {
                let expr = p["expr"].as_str().unwrap_or_default();
                !expr.split(|c| !identifier(c)).any(|word| {
                    !word.is_empty() && pending.iter().any(|other| other["name"] == word)
                })
            })
            .ok_or_else(damaged)?;
        let p = pending.remove(at);
        let name = p["name"].as_str().ok_or_else(damaged)?;
        let mut args = json!({
            "name": names.get(name).ok_or_else(damaged)?,
            "expression": rewrite(p["expr"].as_str().ok_or_else(damaged)?, names),
            "unit": p["unit"].as_str().unwrap_or_default(),
        });
        if let Some(comment) = p["comment"].as_str() {
            args["comment"] = json!(comment);
        }
        if p["model"] == true {
            args["model"] = json!(true);
        } else {
            args["favorite"] = json!(favorites.contains(name));
        }
        ordered.push(args);
    }
    Ok(ordered)
}

fn remap(key: &str, v: &mut Value, prefix: &str, names: &Names, ids: &Ids) -> Result<()> {
    match v {
        Value::Array(list) => {
            for entry in list {
                remap(key, entry, prefix, names, ids)?;
            }
        }
        Value::Object(obj) => {
            let world = obj.get("type").and_then(Value::as_str) == Some("world");
            for (field, value) in obj {
                // A world axis is a literal X, Y or Z, even in models with
                // a user parameter of the same name (e.g. V-slot carriages).
                if world && field == "axis" {
                    continue;
                }
                remap(field, value, prefix, names, ids)?;
            }
        }
        Value::Number(n) if matches!(key, "sketch" | "path_sketch" | "features") => {
            *v = json!(ids
                .get(&n.as_u64().ok_or_else(damaged)?)
                .ok_or_else(damaged)?);
        }
        Value::String(s) => match key {
            "body"
            | "bodies"
            | "body_names"
            | "requested_body_names"
            | "participants"
            | "targets"
            | "body_name_template" => s.insert_str(0, prefix),
            "edge_names" | "face_names" => {
                let refs = ids
                    .iter()
                    .map(|(old, new)| (format!("F{old}"), format!("F{new}")))
                    .collect();
                *s = rewrite(s, &refs);
            }
            "id" | "name" | "type" | "operation" | "unit" => {}
            _ => *s = rewrite(s, names),
        },
        _ => {}
    }
    Ok(())
}

fn feature_args(
    mut feature: Value,
    component: u64,
    prefix: &str,
    names: &Names,
    ids: &Ids,
    dimensions: &[Value],
) -> Result<Value> {
    let f = feature.as_object_mut().ok_or_else(damaged)?;
    f.remove("id");
    f.remove("param_names");
    f.insert("component".into(), json!(component));
    remap("", &mut feature, prefix, names, ids)?;
    let mut args = json!({});
    if let Some(constraints) = feature["sketch"]["constraints"].as_array() {
        let used: Vec<_> = dimensions
            .iter()
            .filter(|d| constraints.iter().any(|c| c["param"] == d["name"]))
            .collect();
        if !used.is_empty() {
            args["params"] = json!(used);
        }
    }
    args["feature"] = feature;
    Ok(args)
}

#[cfg(target_arch = "wasm32")]
pub(super) fn insert(doc: &mut Value, name: &str, params: &Value) -> Result<Value> {
    use super::{command, looks, placement, PluginError};
    let created = command(
        "component.create",
        &json!({"name": name, "grounded":false, "activate":true}),
    )?;
    let component = created["component"].as_u64().ok_or_else(damaged)?;
    let tree = command("component.list", &json!({"compact":true,"bodies":true}))?;
    let prefix = free_prefix(
        component,
        &command(
            "parameters.complete",
            &json!({"prefix":format!("SP{component}_")}),
        )?,
        &tree,
    )?;
    let mut names = Names::new();
    for p in doc["params"].as_array().ok_or_else(damaged)? {
        let key = p["name"].as_str().ok_or_else(damaged)?;
        names.insert(key.to_owned(), format!("{prefix}{key}"));
    }
    let mut dimensions = Vec::new();
    for mut args in parameters(doc, &names)? {
        if args["model"] == true {
            args.as_object_mut().unwrap().remove("model");
            dimensions.push(args);
        } else {
            command("parameters.add", &args)?;
        }
    }
    let root = created["occurrence"].as_u64().ok_or_else(damaged)?;
    let (components, occurrences) = structure::create(doc, component, root)?;
    let joints = joints::apply(doc, &tree, &occurrences, &prefix, &names)?;
    let mut ids = Ids::new();
    let mut warnings = Vec::new();
    let features = doc["features"].as_array_mut().ok_or_else(damaged)?;
    for feature in features {
        let owner = feature["component"].as_u64().unwrap_or(0);
        let id = feature["id"].as_u64().ok_or_else(damaged)?;
        let args = feature_args(
            feature.take(),
            *components.get(&owner).ok_or_else(damaged)?,
            &prefix,
            &names,
            &ids,
            &dimensions,
        )?;
        let added = command("timeline.add", &args)?;
        if let Some(reason) = added["error"].as_str() {
            return Err(PluginError::CommandFailed(
                super::craft::plugin::types::CommandFailure {
                    command: "timeline.add".into(),
                    reason: format!("{}: {reason}", added["name"]),
                },
            ));
        }
        if let Some(note) = added["warning"].as_str() {
            warnings.push(json!(note));
        }
        ids.insert(id, added["feature"].as_u64().ok_or_else(damaged)?);
    }
    rules::apply(doc, &prefix, &names, &ids)?;
    let tree = command("component.list", &json!({"compact":true,"bodies":true}))?;
    let bodies: Names = tree["components"]
        .as_array()
        .ok_or_else(damaged)?
        .iter()
        .filter(|c| components.values().any(|id| c["id"] == *id))
        .flat_map(|c| strings(&c["bodies"]))
        .filter_map(|body| Some((body.strip_prefix(&prefix)?.to_owned(), body.to_owned())))
        .collect();
    if bodies.is_empty() {
        return Err(damaged());
    }
    looks::apply(doc, &bodies, &mut warnings)?;
    let vis = &doc["visibility"];
    let mut hidden: Vec<_> = strings(&vis["hidden_bodies"])
        .filter_map(|s| bodies.get(s))
        .map(|s| json!(s))
        .collect();
    for sketch in vis["hidden_sketches"].as_array().into_iter().flatten() {
        if let Some(id) = sketch.as_u64().and_then(|id| ids.get(&id)) {
            hidden.push(json!(id));
        }
    }
    if !hidden.is_empty() {
        command(
            "browser.visibility",
            &json!({"items":hidden,"visible":false}),
        )?;
    }
    command("component.activate.parent", &json!({}))?;
    if params["position"] == true {
        let mut movement = json!({"occurrence":created["occurrence"]});
        placement(params, &mut movement);
        command("occurrence.move", &movement)?;
    }
    Ok(json!({
        "component": component, "occurrence": created["occurrence"], "name": created["name"],
        "created_bodies": bodies.values().collect::<Vec<_>>(), "warnings": warnings,
        "joints": joints, "parameters": names, "features": ids.values().collect::<Vec<_>>(),
    }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn keeps_user_names_and_earlier_components_intact() {
        let tree = json!({"components":[{"bodies":["SP1_2_Ring"]}]});
        let matches = json!({"suggestions":[{"text":"SP1_Height"}]});
        assert_eq!(free_prefix(1, &matches, &tree).unwrap(), "SP1_3_");
        assert_eq!(free_prefix(2, &matches, &tree).unwrap(), "SP2_");
    }

    #[test]
    fn remaps_references_without_renaming_unrelated_text() {
        let mut f = json!({"id": 6, "param_names":["d8"],"features":[1, 10],"sketch":10,
            "edge_names":["F1:top|F10:bottom"],"name":"Length", "body":"Pin",
            "extent":{"distance":"Length * 2 + ThreadLength"}});
        let names = Names::from([("Length".into(), "SP3_Length".into())]);
        let args = feature_args(
            f.take(),
            3,
            "SP3_",
            &names,
            &Ids::from([(1, 10), (10, 21)]),
            &[],
        )
        .unwrap();
        let f = &args["feature"];
        assert_eq!(f["edge_names"][0], "F10:top|F21:bottom");
        assert_eq!(f["features"], json!([10, 21]));
        assert_eq!(f["sketch"], 21);
        assert_eq!(f["extent"]["distance"], "SP3_Length * 2 + ThreadLength");
        assert_eq!(f["name"], "Length");
        assert_eq!(f["body"], "SP3_Pin");
        assert!(f.get("id").is_none() && f.get("param_names").is_none());
    }

    #[test]
    fn world_axis_and_user_dimension_can_share_a_name() {
        let names = Names::from([("Z".into(), "SP1_Z".into())]);
        let mut f = json!({"axis":{"type":"world","axis":"Z"},"offset":"Z / 2"});
        remap("", &mut f, "SP1_", &names, &Ids::new()).unwrap();
        assert_eq!(f["axis"]["axis"], "Z");
        assert_eq!(f["offset"], "SP1_Z / 2");
    }

    #[test]
    fn creates_dependencies_first_and_preserves_favorites() {
        let d = json!({"favorites":["Length"],"params":[{"name":"Length","expr":"Pitch*3"},{"name":"Pitch","expr":"1 mm"}]});
        let names = Names::from([
            ("Length".into(), "SP1_Length".into()),
            ("Pitch".into(), "SP1_Pitch".into()),
        ]);
        let ordered = parameters(&d, &names).unwrap();
        assert_eq!(ordered[0]["name"], "SP1_Pitch");
        assert_eq!(ordered[1]["expression"], "SP1_Pitch*3");
        assert_eq!(ordered[1]["favorite"], true);
    }
}
