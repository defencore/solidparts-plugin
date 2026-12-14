//! Replay only material and finish assignments on the bodies we just created.
#![cfg(target_arch = "wasm32")]

use super::{command, damaged, PluginError, Result};
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

const LIST: &str = "material.list";
const CREATE: &str = "material.create";
const ASSIGN: &str = "material.assign";
const APPEARANCE: &str = "appearance.assign";

fn fresh_name(body: &str, name: &str, taken: &mut BTreeSet<String>) -> String {
    let prefix = body
        .split_once('_')
        .map(|(id, _)| id)
        .filter(|id| id.len() <= 32)
        .unwrap_or("SP");
    // Keep the counter before the name so truncation cannot discard it.
    for n in 1.. {
        let suffix = if n == 1 {
            String::new()
        } else {
            format!("{n}_")
        };
        let candidate: String = format!("{prefix}_{suffix}{}", name.trim())
            .chars()
            .take(128)
            .collect();
        if taken.insert(candidate.trim_end().to_lowercase()) {
            return candidate.trim_end().to_owned();
        }
    }
    unreachable!()
}

fn copy_finish(args: &mut Value, look: &Value) {
    // Ignore any target selectors embedded in the source data.
    for key in ["color", "opacity", "pbr"] {
        if let Some(value) = look.get(key) {
            args[key] = value.clone();
        }
    }
}

pub(super) fn apply(
    doc: &Value,
    bodies: &BTreeMap<String, String>,
    warnings: &mut Vec<Value>,
) -> Result<()> {
    let mut materials: BTreeMap<&str, Vec<&str>> = BTreeMap::new();
    let mut finishes: BTreeMap<&str, &Value> = BTreeMap::new();
    for (source, target) in bodies {
        if let Some(name) = doc["materials"][source].as_str() {
            materials.entry(name).or_default().push(target);
        }
        let look = &doc["appearances"]["bodies"][source];
        if !look["color"].is_null() {
            finishes.insert(target, look);
        }
    }

    if !materials.is_empty() {
        let list = command(LIST, &json!({}))?;
        let library = list["materials"].as_array().ok_or_else(damaged)?;
        let mut taken: BTreeSet<_> = library
            .iter()
            .filter_map(|m| m["name"].as_str())
            .map(str::to_lowercase)
            .collect();
        let custom = doc["user_materials"]
            .as_array()
            .map_or(&[][..], Vec::as_slice);
        for (name, targets) in materials {
            let material = if let Some(def) = custom.iter().find(|m| m["name"] == name) {
                // A namesake in this design may have different physical properties.
                // Give this component its own material without editing any prior definition.
                let local = fresh_name(targets[0], name, &mut taken);
                let mut args = json!({"name": local, "density_g_cm3": def["density"]});
                copy_finish(&mut args, &def["appearance"]);
                if let Some(card) = def.get("physical_card") {
                    args["physical_card"] = card.clone();
                }
                match command(CREATE, &args) {
                    Ok(_) => local,
                    Err(PluginError::CommandFailed(error)) => {
                        warnings.push(json!(format!(
                            "Could not create {name}. Check the physical material before using mass properties. {}",
                            error.reason
                        )));
                        if !def["appearance"]["color"].is_null() {
                            for body in targets {
                                finishes.entry(body).or_insert(&def["appearance"]);
                            }
                        }
                        continue;
                    }
                    Err(error) => return Err(error),
                }
            } else if library
                .iter()
                .any(|m| m["name"] == name && m["user"] != true)
            {
                name.to_owned()
            } else {
                warnings.push(json!(format!(
                    "Physical material {name} is unavailable. Check mass properties."
                )));
                continue;
            };
            command(ASSIGN, &json!({"material": material, "bodies": targets}))?;
        }
    }

    // A pattern can repeat a finish many times. Spend one host call per distinct look.
    let mut groups: Vec<(&Value, Vec<&str>)> = Vec::new();
    for (target, look) in finishes {
        if let Some((_, names)) = groups.iter_mut().find(|(other, _)| *other == look) {
            names.push(target);
        } else {
            groups.push((look, vec![target]));
        }
    }
    for (look, names) in groups {
        let mut args = json!({"bodies": names});
        copy_finish(&mut args, look);
        if let Some(label) = look["name"].as_str() {
            args["name"] = json!(label);
        }
        command(APPEARANCE, &args)?;
    }
    Ok(())
}
