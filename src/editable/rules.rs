//! Preserve the selected part's edit constraints without importing its configuration table.
use super::{rewrite, Ids, Names};
use crate::{damaged, Result};
use serde_json::{json, Value};
use std::collections::BTreeSet;

fn parameter(value: &mut Value, names: &Names) -> Result<()> {
    let key = value.as_str().ok_or_else(damaged)?;
    *value = json!(names.get(key).ok_or_else(damaged)?);
    Ok(())
}

fn expression(value: &mut Value, names: &Names) -> Result<()> {
    *value = json!(rewrite(value.as_str().ok_or_else(damaged)?, names));
    Ok(())
}

fn scoped_rules(
    source: &[Value],
    existing: &[Value],
    prefix: &str,
    names: &Names,
    ids: &Ids,
) -> Result<Vec<Value>> {
    // config.rule replaces any matching ID. Allocate fresh IDs even when a user
    // has already used this component's prefix for an unrelated rule.
    let occupied: BTreeSet<_> = existing
        .iter()
        .filter_map(|r| r["id"].as_str())
        .map(str::to_ascii_lowercase)
        .collect();
    let mut next = (1..)
        .map(|n| format!("{prefix}rule_{n}"))
        .filter(|id| !occupied.contains(&id.to_ascii_lowercase()));
    let mut rules = source.to_vec();
    for rule in &mut rules {
        let name = rule["name"].as_str().ok_or_else(damaged)?;
        rule["name"] = json!(format!("{prefix}{name}")
            .chars()
            .take(128)
            .collect::<String>());
        rule["id"] = json!(next.next().ok_or_else(damaged)?);
        let condition = &mut rule["condition"];
        match condition["type"].as_str() {
            Some("always") => {}
            Some("parameter") => {
                parameter(&mut condition["parameter"], names)?;
                expression(&mut condition["expression"], names)?;
            }
            _ => return Err(damaged()),
        }
        let effect = &mut rule["effect"];
        match effect["type"].as_str() {
            Some("allow_parameter_values") => {
                parameter(&mut effect["parameter"], names)?;
                for value in effect["expressions"].as_array_mut().ok_or_else(damaged)? {
                    expression(value, names)?;
                }
            }
            Some("drive_suppression") => {
                let feature = effect["feature"].as_u64().ok_or_else(damaged)?;
                effect["feature"] = json!(ids.get(&feature).ok_or_else(damaged)?);
            }
            _ => return Err(damaged()),
        }
    }
    Ok(rules)
}

#[cfg(target_arch = "wasm32")]
pub(super) fn apply(doc: &Value, prefix: &str, names: &Names, ids: &Ids) -> Result<()> {
    use crate::command;
    let source = &doc["configs"]["rules"];
    if source.is_null() || source.as_array().is_some_and(Vec::is_empty) {
        return Ok(());
    }
    let table = command("config.rules", &json!({}))?;
    let rules = scoped_rules(
        source.as_array().ok_or_else(damaged)?,
        table["rules"].as_array().ok_or_else(damaged)?,
        prefix,
        names,
        ids,
    )?;
    // SolidCraft needs at least one configuration row. An empty Default row
    // adds no columns, so activating it cannot reset an inserted dimension.
    if table["rows"].as_array().ok_or_else(damaged)?.is_empty() {
        command("config.configure", &json!({}))?;
    }
    // Install paired suppression rules together, in their original order.
    command("config.rule", &json!({"rules": rules}))?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn scopes_edit_limits_and_switches_without_replacing_existing_rules() {
        let source = [
            json!({"name":"Available Teeth", "id":"profiles", "enforce_on_edit":true,
                "condition":{"type":"always"},
                "effect":{"type":"allow_parameter_values","parameter":"Teeth","expressions":["20","28"]}}),
            json!({"name":"Use outline", "id":"F3-eq",
                "condition":{"type":"parameter","parameter":"Teeth","operator":"eq","expression":"20"},
                "effect":{"type":"drive_suppression","feature":3,"value":false}}),
        ];
        let names = Names::from([("Teeth".into(), "SP8_Teeth".into())]);
        let existing = [json!({"id":"SP8_rule_1"})];
        let rules =
            scoped_rules(&source, &existing, "SP8_", &names, &Ids::from([(3, 19)])).unwrap();
        assert_eq!(rules[0]["id"], "SP8_rule_2");
        assert_eq!(rules[1]["id"], "SP8_rule_3");
        assert_eq!(rules[0]["enforce_on_edit"], true);
        assert_eq!(rules[0]["effect"]["parameter"], "SP8_Teeth");
        assert_eq!(rules[1]["condition"]["parameter"], "SP8_Teeth");
        assert_eq!(rules[1]["effect"]["feature"], 19);
        assert_eq!(rules[1]["effect"]["value"], false);
        assert!(scoped_rules(&source, &[], "SP8_", &names, &Ids::new()).is_err());
        assert!(scoped_rules(&source, &[], "SP8_", &Names::new(), &Ids::new()).is_err());
    }
}
