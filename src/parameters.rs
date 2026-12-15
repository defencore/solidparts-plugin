//! Catalog inputs and persistent, component-scoped editing for MCP and scripts.
//! The design owns its parameter bindings, even after a catalog update.
use super::{damaged, invalid, Result};
use serde_json::{json, Value};
use std::collections::BTreeMap;

fn literal(text: &str, unit: &str) -> Option<f64> {
    let text = text.trim();
    let number = text.strip_suffix(unit).unwrap_or(text).trim_end();
    number.parse::<f64>().ok().filter(|n| n.is_finite())
}

pub(super) fn describe(doc: &Value, editable: bool) -> Result<Vec<Value>> {
    let mut fields = Vec::new();
    for p in doc["params"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(|p| p["model"] != true)
    {
        let name = p["name"].as_str().ok_or_else(damaged)?;
        let expr = p["expr"].as_str().ok_or_else(damaged)?;
        let unit = p["unit"].as_str().unwrap_or_default();
        let value = literal(expr, unit);
        let mut field = json!({
            "name": name, "unit": unit, "expression": expr, "value": value,
            "editable": editable && value.is_some(),
            "favorite": doc["favorites"].as_array().is_some_and(|keys| keys.iter().any(|k| k == name)),
        });
        if let Some(comment) = p["comment"].as_str().filter(|s| !s.is_empty()) {
            field["comment"] = json!(comment);
        }
        for rule in doc["configs"]["rules"].as_array().into_iter().flatten() {
            let effect = &rule["effect"];
            if rule["enabled"] != false
                && rule["condition"]["type"] == "always"
                && effect["type"] == "allow_parameter_values"
                && effect["parameter"] == name
            {
                field["allowed"] = effect["expressions"].clone();
            }
        }
        fields.push(field);
    }
    Ok(fields)
}

// Store only local names and their constraints. Never trust arbitrary destination
// names read from metadata, or guess a prefix when a name collision occurred.
pub(super) fn bind(identity: &mut Value, fields: &[Value], reply: &Value) -> Result<()> {
    let mut inputs = Vec::new();
    for field in fields {
        let name = field["name"].as_str().ok_or_else(damaged)?;
        let prefix = reply["parameters"][name]
            .as_str()
            .and_then(|n| n.strip_suffix(name))
            .ok_or_else(damaged)?;
        identity["prefix"] = json!(prefix);
        inputs.push(json!([name, field["editable"], field["allowed"]]));
    }
    identity["inputs"] = json!(inputs);
    Ok(())
}

fn live_fields(component: u64, identity: &Value, host: &Value) -> Result<Vec<Value>> {
    if identity["editable"] != true {
        return Ok(Vec::new());
    }
    let inputs = identity["inputs"].as_array().ok_or_else(damaged)?;
    if inputs.is_empty() {
        return Ok(Vec::new());
    }
    let base = format!("SP{component}_");
    let prefix = identity["prefix"]
        .as_str()
        .filter(|p| {
            p.strip_prefix(&base).is_some_and(|rest| {
                rest.is_empty()
                    || rest
                        .strip_suffix('_')
                        .is_some_and(|v| !v.is_empty() && v.bytes().all(|c| c.is_ascii_digit()))
            })
        })
        .ok_or_else(|| {
            invalid(
                "component",
                "The stored parameter prefix does not belong to this component.",
            )
        })?;
    let by_name: BTreeMap<_, _> = host["parameters"]
        .as_array()
        .ok_or_else(damaged)?
        .iter()
        .filter_map(|v| Some((v["name"].as_str()?, v)))
        .collect();
    let mut fields = Vec::new();
    for input in inputs {
        let name = input[0].as_str().ok_or_else(damaged)?;
        let actual = format!("{prefix}{name}");
        let mut field = json!({"name":name,"actual":actual,"editable":false});
        if let Some(&p) = by_name.get(actual.as_str()) {
            for key in [
                "value",
                "expression",
                "unit",
                "comment",
                "favorite",
                "error",
            ] {
                if !p[key].is_null() {
                    field[key] = p[key].clone();
                }
            }
            // display_value is in the indicated unit (angles in degrees).
            if p["display_value"].is_number() {
                field["value"] = p["display_value"].clone();
            }
            field["editable"] = json!(
                input[1] == true
                    && p["source"] == "user"
                    && p["read_only"] != true
                    && literal(
                        p["expression"].as_str().unwrap_or_default(),
                        p["unit"].as_str().unwrap_or_default()
                    )
                    .is_some()
            );
            if input[2].is_array() {
                field["allowed"] = input[2].clone();
            }
        } else {
            field["error"] = json!("Missing or renamed in this design.");
        }
        fields.push(field);
    }
    Ok(fields)
}

fn checked_changes(fields: &[Value], changes: &Value) -> Result<Value> {
    let changes = changes
        .as_object()
        .filter(|map| !map.is_empty())
        .ok_or_else(|| {
            invalid(
                "changes",
                "Provide one or more local parameter names and numeric values.",
            )
        })?;
    let mut updates = json!({});
    for (key, value) in changes {
        let field = fields.iter().find(|f| f["name"] == *key && f["editable"] == true)
            .ok_or_else(|| invalid("changes", &format!("{key} is not an editable input of this component. Read solidparts.parameters.")))?;
        let unit = field["unit"].as_str().unwrap_or_default();
        let number = value
            .as_f64()
            .or_else(|| literal(value.as_str()?, unit))
            .ok_or_else(|| {
                invalid(
                    "changes",
                    &format!("Expected a numeric value for {key} in its listed units."),
                )
            })?;
        if let Some(choices) = field["allowed"].as_array() {
            if !choices
                .iter()
                .any(|v| v.as_str().and_then(|v| literal(v, unit)) == Some(number))
            {
                return Err(invalid(
                    "changes",
                    &format!("Allowed values for {key} are {}.", field["allowed"]),
                ));
            }
        }
        let actual = field["actual"].as_str().ok_or_else(damaged)?;
        updates[actual] = json!(format!("{number} {unit}").trim_end());
    }
    Ok(updates)
}

#[cfg(target_arch = "wasm32")]
mod host {
    use super::*;
    use crate::command;

    const KEY: &str = "io.solidparts.instance";

    pub(crate) fn remember(component: u64, identity: &Value) -> Result<()> {
        command(
            "component.metadata.set",
            &json!({"component":component, "values":{(KEY):identity}}),
        )?;
        Ok(())
    }

    fn lookup(component: u64) -> Result<Value> {
        Ok(command("component.metadata", &json!({"component":component}))?["metadata"][KEY].take())
    }

    fn summary(component: u64, identity: &Value) -> Value {
        json!({"component":component,"part":identity["part"],"size":identity["size"],
               "mode":identity["mode"],"editable":identity["editable"],"assembly":identity["assembly"]})
    }

    pub(crate) fn instances(params: &Value) -> Result<Value> {
        let tree = command("component.list", &json!({"compact":true}))?;
        let components = tree["components"].as_array().ok_or_else(damaged)?;
        // Bound metadata reads even for designs with many ordinary components.
        let offset = params["offset"]
            .as_u64()
            .unwrap_or(0)
            .min(components.len() as u64) as usize;
        let limit = params["limit"].as_u64().unwrap_or(100).clamp(1, 100) as usize;
        let mut rows = Vec::new();
        for c in components.iter().skip(offset).take(limit) {
            let id = c["id"].as_u64().ok_or_else(damaged)?;
            if id == 0 {
                continue;
            }
            let identity = lookup(id)?;
            if identity["part"].is_string() {
                let mut row = summary(id, &identity);
                row["name"] = c["name"].clone();
                row["occurrences"] = json!(c["occurrences"]
                    .as_array()
                    .into_iter()
                    .flatten()
                    .map(|o| &o["id"])
                    .collect::<Vec<_>>());
                rows.push(row);
            }
        }
        let mut result = json!({"instances":rows});
        if offset + limit < components.len() {
            result["next_offset"] = json!(offset + limit);
        }
        Ok(result)
    }

    fn read(component: u64, identity: &Value) -> Result<Vec<Value>> {
        live_fields(
            component,
            identity,
            &command("parameters.list", &json!({"filter":"user"}))?,
        )
    }

    pub(crate) fn change(component: u64, identity: &Value, changes: &Value) -> Result<()> {
        let updates = checked_changes(&read(component, identity)?, changes)?;
        let result = command("parameters.change", &json!({"changes":updates}))?;
        // A successful host command can still report a failed feature rebuild.
        // Returning Err rolls back the entire entry, including a new insertion.
        if let Some(error) = result["errors"].as_array().and_then(|a| a.first()) {
            return Err(invalid(
                "changes",
                &format!("Could not rebuild the design. {error}"),
            ));
        }
        Ok(())
    }

    pub(crate) fn inspect(params: &Value, edit: bool) -> Result<Value> {
        let id = params["component"]
            .as_u64()
            .filter(|&v| v > 0)
            .ok_or_else(|| invalid("component", "Use a component ID from solidparts.instances."))?;
        let identity = lookup(id)?;
        if !identity["part"].is_string() {
            return Err(invalid(
                "component",
                "No SolidParts bindings on this component. Use solidparts.instances.",
            ));
        }
        if edit {
            change(id, &identity, &params["changes"])?;
        }
        let mut result = summary(id, &identity);
        if let Some(joints) = identity.get("joints") {
            result["joints"] = joints.clone();
        } else if identity["editable"] == true && identity["assembly"] == true {
            result["warning"] = json!("This component predates native joint bindings. Its placements are fixed. Reinsert with SolidParts 1.0.5 or later for automatic positioning.");
        }
        result["parameters"] = json!(read(id, &identity)?);
        Ok(result)
    }
}
#[cfg(target_arch = "wasm32")]
pub(super) use host::{change, inspect, instances, remember};

#[cfg(test)]
mod tests {
    use super::*;

    fn fixture() -> (Value, Value, Vec<Value>) {
        let doc = json!({
            "params":[{"name":"Length","expr":"20 mm","unit":"mm","comment":"Shaft length"},
                      {"name":"Thread","expr":"1","unit":""},
                      {"name":"Half","expr":"Length/2","unit":"mm"},
                      {"name":"d0","expr":"3 mm","model":true}],
            "favorites":["Length"],
            "configs":{"rules":[{"condition":{"type":"always"},"effect":{"type":"allow_parameter_values","expressions":["0","1"],"parameter":"Thread"}}]}
        });
        let fields = describe(&doc, true).unwrap();
        let mut identity = json!({"editable":true});
        let reply = json!({"parameters":{"Length":"SP7_2_Length","Thread":"SP7_2_Thread","Half":"SP7_2_Half"}});
        bind(&mut identity, &fields, &reply).unwrap();
        let host = json!({"parameters":[
            {"name":"SP7_Length","expression":"9 mm","source":"user","unit":"mm","value":9},
            {"name":"SP7_2_Length","expression":"20 mm","source":"user","unit":"mm","value":20},
            {"name":"SP7_2_Thread","expression":"1","source":"user","unit":"","value":1},
            {"name":"SP7_2_Half","expression":"SP7_2_Length/2","source":"user","unit":"mm","value":10}
        ]});
        (identity, host, fields)
    }

    #[test]
    fn discovers_local_inputs_and_config_choices() {
        let (_, _, fields) = fixture();
        assert_eq!(fields.len(), 3);
        assert_eq!(fields[0]["value"], 20.0);
        assert_eq!(fields[0]["favorite"], true);
        assert_eq!(fields[1]["allowed"], json!(["0", "1"]));
        assert_eq!(fields[2]["editable"], false);
        assert!(fields[2]["value"].is_null());
    }

    #[test]
    fn resolves_only_the_inserted_copy_and_rejects_mixed_invalid_batches() {
        let (identity, host, _) = fixture();
        let fields = live_fields(7, &identity, &host).unwrap();
        assert_eq!(
            checked_changes(&fields, &json!({"Length":23.5,"Thread":"0"})).unwrap(),
            json!({"SP7_2_Length":"23.5 mm","SP7_2_Thread":"0"})
        );
        for changes in [
            json!({}),
            json!({"Length":"1 deg"}),
            json!({"Length":"NaN"}),
            json!({"Length":"SP7_Length"}),
            json!({"Length":30,"Thread":2}),
            json!({"Length":20,"Half":10}),
            json!({"SP7_Length":"25 mm"}),
        ] {
            assert!(checked_changes(&fields, &changes).is_err());
        }
        assert!(live_fields(4, &identity, &host).is_err());
    }

    #[test]
    fn respects_external_formulas_missing_values_and_locked_inputs() {
        let (identity, mut host, _) = fixture();
        host["parameters"][1]["expression"] = json!("OtherLength * 2");
        host["parameters"][2]["read_only"] = json!(true);
        host["parameters"].as_array_mut().unwrap().pop();
        let fields = live_fields(7, &identity, &host).unwrap();
        assert!(fields.iter().all(|p| p["editable"] == false));
        assert!(fields[2]["error"].is_string());
    }
}
