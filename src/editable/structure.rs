//! Rebuild the source hierarchy inside one new component. Occurrence transforms
//! in a .sc file are column-major. occurrence.move takes row-major matrices.
#[cfg(target_arch = "wasm32")]
use super::Ids;
use crate::{damaged, Result};
use serde_json::{json, Value};

fn matrix(transform: &Value) -> Result<Option<Value>> {
    if transform.is_null() {
        return Ok(None);
    }
    let mut rows = [[0.; 4]; 3];
    let mut identity = true;
    for (r, row) in rows.iter_mut().enumerate() {
        for (c, cell) in row.iter_mut().enumerate() {
            *cell = transform[c][r].as_f64().ok_or_else(damaged)?;
            identity &= *cell == if r == c { 1. } else { 0. };
        }
    }
    Ok((!identity).then(|| json!(rows)))
}

#[cfg(target_arch = "wasm32")]
fn metadata(component: u64, source: &Value) -> Result<()> {
    let mut args = json!({"component":component});
    for field in [
        "part_number",
        "description",
        "revision",
        "bom_type",
        "finish",
    ] {
        if let Some(text) = source["metadata"][field].as_str() {
            args[field] = json!(text);
        }
    }
    if args.as_object().unwrap().len() > 1 {
        crate::command("component.metadata.set", &args)?;
    }
    Ok(())
}

#[cfg(target_arch = "wasm32")]
pub(super) fn create(doc: &Value, root: u64, root_occurrence: u64) -> Result<(Ids, Ids)> {
    use crate::command;
    let mut components = Ids::from([(0, root)]);
    let mut occurrences = Ids::from([(0, root_occurrence)]);
    let driven: std::collections::BTreeSet<_> = doc["assembly"]["joints"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(|j| j["b"]["occurrence"].as_u64())
        .collect();
    metadata(root, doc)?;
    let mut pending: Vec<_> = doc["components"].as_array().into_iter().flatten().collect();
    let placements = doc["occurrences"].as_array().map_or(&[][..], Vec::as_slice);
    while !pending.is_empty() {
        let at = pending
            .iter()
            .position(|part| {
                part["parent"]
                    .as_u64()
                    .is_some_and(|id| components.contains_key(&id))
            })
            .ok_or_else(damaged)?;
        let part = pending.remove(at);
        let old = part["id"].as_u64().ok_or_else(damaged)?;
        let parent = components[&part["parent"].as_u64().ok_or_else(damaged)?];
        let mut instances = placements.iter().filter(|o| o["component"] == old);
        let first = instances.next().ok_or_else(damaged)?;
        let mut args = json!({
            "name": part["name"], "parent": parent, "activate": false,
            "grounded": first["grounded"] == true,
        });
        if part["metadata"]["virtual"] == true {
            args["virtual"] = json!(true);
        }
        let created = command("component.create", &args)?;
        let id = created["component"].as_u64().ok_or_else(damaged)?;
        components.insert(old, id);
        metadata(id, part)?;
        // Copy from the identity placement before moving it, including when a
        // subsequent instance is placed at the parent's origin.
        for placement in instances.chain(std::iter::once(first)) {
            let occurrence = if placement["id"] == first["id"] {
                created["occurrence"].clone()
            } else {
                let copy = command(
                    "occurrence.copy",
                    &json!({"occurrence":created["occurrence"], "parent":parent}),
                )?;
                copy["occurrence"].clone()
            };
            let source = placement["id"].as_u64().ok_or_else(damaged)?;
            occurrences.insert(source, occurrence.as_u64().ok_or_else(damaged)?);
            // Joint offsets are absolute in the source frame, not an additional move.
            if driven.contains(&source) {
                continue;
            }
            if let Some(to) = matrix(&placement["transform"])? {
                command(
                    "occurrence.move",
                    &json!({"occurrence":occurrence, "to_matrix":to,
                    "space":"local","move_grounded":true}),
                )?;
            }
        }
    }
    Ok((components, occurrences))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn preserves_rotations_and_offsets_in_the_parent_frame() {
        let t = json!([[0, 1, 0, 0], [-1, 0, 0, 0], [0, 0, 1, 0], [12, 2, 3, 1]]);
        assert_eq!(
            matrix(&t).unwrap().unwrap(),
            json!([[0., -1., 0., 12.], [1., 0., 0., 2.], [0., 0., 1., 3.]])
        );
        assert!(matrix(&json!([
            [1, 0, 0, 0],
            [0, 1, 0, 0],
            [0, 0, 1, 0],
            [0, 0, 0, 1]
        ]))
        .unwrap()
        .is_none());
        assert!(matrix(&json!([[1]])).is_err());
    }
}
