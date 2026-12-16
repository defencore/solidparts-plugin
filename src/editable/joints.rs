//! Replay the assembly's local reference frames, not its last solved positions.
//! Only mapped IDs from this insertion may be used as endpoints.
use super::{rewrite, Ids, Names};
use crate::{damaged, Result};
use serde_json::{json, Value};
use std::collections::BTreeMap;

fn mapped(ids: &Ids, id: &Value) -> Result<u64> {
    id.as_u64()
        .and_then(|id| ids.get(&id))
        .copied()
        .ok_or_else(damaged)
}

fn expression(value: &Value, names: &Names) -> Result<Value> {
    match value {
        Value::String(s) => Ok(json!(rewrite(s, names))),
        Value::Number(_) => Ok(value.clone()),
        _ => Err(damaged()),
    }
}

// joint.create reads points and directions in world coordinates. Walk from the
// insertion frame outwards for a design edited inside a rotated subassembly.
#[derive(Default)]
struct Frame<'a> {
    transforms: Vec<&'a Value>,
    positioned: BTreeMap<u64, &'a Value>,
}

impl<'a> Frame<'a> {
    fn active(tree: &'a Value) -> Result<Self> {
        let mut transforms = Vec::new();
        for id in tree["active_path"].as_array().into_iter().flatten().rev() {
            let occurrence = tree["components"]
                .as_array()
                .ok_or_else(damaged)?
                .iter()
                .flat_map(|c| c["occurrences"].as_array().into_iter().flatten())
                .find(|o| o["id"] == *id)
                .ok_or_else(damaged)?;
            if let Some(matrix) = occurrence.get("transform") {
                transforms.push(matrix);
            }
        }
        Ok(Self {
            transforms,
            ..Self::default()
        })
    }

    fn world(&self, source: u64, v: &Value, point: bool) -> Result<Value> {
        let mut xyz = [0.; 3];
        for (i, coord) in xyz.iter_mut().enumerate() {
            *coord = v[i].as_f64().ok_or_else(damaged)?;
        }
        for matrix in self
            .positioned
            .get(&source)
            .into_iter()
            .chain(&self.transforms)
        {
            let old = xyz;
            for (r, coord) in xyz.iter_mut().enumerate() {
                *coord = if point {
                    matrix[3][r].as_f64().ok_or_else(damaged)?
                } else {
                    0.
                };
                for (c, x) in old.iter().enumerate() {
                    *coord += matrix[c][r].as_f64().ok_or_else(damaged)? * x;
                }
            }
        }
        Ok(json!(xyz))
    }

    fn endpoint(&self, side: &Value, occurrences: &Ids) -> Result<Value> {
        let source = side["occurrence"].as_u64().ok_or_else(damaged)?;
        let snap = &side["snap"];
        let point = match snap["type"].as_str() {
            Some("frame") => &snap["origin"],
            Some("point") => &snap["point"],
            _ => return Err(damaged()),
        };
        let mut args = json!({
            "occurrence": mapped(occurrences, &side["occurrence"])?,
            "point": self.world(source,point, true)?, "z": self.world(source,&snap["z"], false)?
        });
        if !snap["x"].is_null() {
            args["x"] = self.world(source, &snap["x"], false)?;
        }
        Ok(args)
    }
}

fn joint(
    j: &Value,
    frame: &Frame,
    occurrences: &Ids,
    prefix: &str,
    names: &Names,
) -> Result<Value> {
    let kind = j["kind"].as_str().ok_or_else(damaged)?;
    if !matches!(kind, "rigid" | "revolute" | "slider") {
        return Err(damaged());
    }
    let mut args = json!({
        "name":format!("{prefix}{}",j["name"].as_str().ok_or_else(damaged)?),
        "type":kind, "quiet":true, "flip":j["flip"],
        "a":frame.endpoint(&j["a"],occurrences)?, "b":frame.endpoint(&j["b"],occurrences)?,
    });
    let exprs = &j["exprs"];
    for (key, fallback) in [
        ("angle", &j["angle"]),
        ("offset", &j["offset"]),
        ("offset_x", &j["offset_xy"][0]),
        ("offset_y", &j["offset_xy"][1]),
    ] {
        args[key] = match exprs.get(key) {
            Some(expr) => expression(expr, names)?,
            None if key == "angle" => json!(fallback.as_f64().ok_or_else(damaged)?.to_degrees()),
            None => expression(fallback, names)?,
        };
    }
    if kind != "rigid" {
        let value = |input: &Value, expr: &Value| -> Result<Value> {
            if !expr.is_null() {
                return expression(expr, names);
            }
            let n = input.as_f64().ok_or_else(damaged)?;
            Ok(json!(if kind == "revolute" {
                n.to_degrees()
            } else {
                n
            }))
        };
        args["values"] = json!([value(&j["values"][0], &exprs["values"][0])?]);
        if !j["limits"][0].is_null() {
            args["limits"] = json!([[
                value(&j["limits"][0][0], &exprs["limits"][0][0])?,
                value(&j["limits"][0][1], &exprs["limits"][0][1])?,
            ]]);
        }
    }
    Ok(args)
}

fn link(l: &Value, ids: &Ids, names: &Names, source: &[Value]) -> Result<(&'static str, Value)> {
    let mut args = json!({"a":mapped(ids,&l["a"])?, "b":mapped(ids,&l["b"])?});
    let coupling = &l["coupling"];
    if coupling["reverse"] == true {
        args["reverse"] = json!(true);
    }
    let command = match coupling["type"].as_str() {
        Some("gear") => {
            args["ra"] = expression(&coupling["ra"], names)?;
            args["rb"] = expression(&coupling["rb"], names)?;
            args["internal"] = json!(coupling["internal"] == true);
            "joint.gear"
        }
        Some("rack_pinion") => {
            args["radius"] = expression(&coupling["radius"], names)?;
            "joint.rack_pinion"
        }
        Some("screw") => {
            args["pitch"] = expression(&coupling["pitch"], names)?;
            "joint.screw"
        }
        None if coupling.is_null() => {
            // The document stores mm and radians. joint.motion_link uses mm
            // and degrees. Its slope has units of follower / driver, while
            // the offset has units of the follower only.
            let scale = |side: &str| -> Result<f64> {
                let joint = source
                    .iter()
                    .find(|j| j["id"] == l[side])
                    .ok_or_else(damaged)?;
                match joint["kind"].as_str() {
                    Some("slider") => Ok(1.),
                    Some("revolute") => Ok(1_f64.to_degrees()),
                    _ => Err(damaged()),
                }
            };
            let output = scale("b")?;
            args["ratio"] =
                json!(l["ratio"].as_f64().ok_or_else(damaged)? * (output / scale("a")?));
            args["offset"] = json!(l["offset"].as_f64().ok_or_else(damaged)? * output);
            "joint.motion_link"
        }
        _ => return Err(damaged()),
    };
    Ok((command, args))
}

// A direct joint.drive replaces a value expression. Advertise the source of
// control so agents can edit the driving parameter or input joint instead.
fn control(j: &Value, assembly: &Value) -> Value {
    let mut row = json!({"name":j["name"],"type":j["kind"],
        "unit":if j["kind"] == "slider" {"mm"} else {"deg"}});
    if let Some(expr) = j["exprs"]["values"][0].as_str() {
        row["control"] = json!("parameter");
        row["expression"] = json!(expr);
    } else if assembly["links"]
        .as_array()
        .into_iter()
        .flatten()
        .any(|l| l["b"] == j["id"])
    {
        row["control"] = json!("linked");
    } else {
        row["control"] = json!("input");
    }
    row
}

#[cfg(target_arch = "wasm32")]
pub(crate) fn describe(doc: &Value) -> Value {
    let assembly = &doc["assembly"];
    Value::Array(
        assembly["joints"]
            .as_array()
            .into_iter()
            .flatten()
            .filter(|j| j["kind"] != "rigid")
            .map(|j| control(j, assembly))
            .collect(),
    )
}

#[cfg(target_arch = "wasm32")]
fn solve(id: &str, args: &Value) -> Result<Value> {
    let reply = crate::command(id, args)?;
    for key in ["errors", "conflicts"] {
        if let Some(error) = reply[key].as_array().and_then(|v| v.first()) {
            return Err(crate::invalid(
                "part",
                &format!("Could not solve the mechanism. {error}"),
            ));
        }
    }
    Ok(reply)
}

#[cfg(target_arch = "wasm32")]
pub(super) fn apply(
    doc: &Value,
    tree: &Value,
    occurrences: &Ids,
    prefix: &str,
    names: &Names,
) -> Result<Value> {
    let assembly = &doc["assembly"];
    let source = assembly["joints"].as_array().map_or(&[][..], Vec::as_slice);
    let mut ids = Ids::new();
    let mut joints = Vec::new();
    if !source.is_empty() {
        let mut frame = Frame::active(tree)?;
        let placements: BTreeMap<_, _> = doc["occurrences"]
            .as_array()
            .into_iter()
            .flatten()
            .filter_map(|o| Some((o["id"].as_u64()?, o.get("transform")?)))
            .collect();
        frame.positioned = placements.clone();
        for j in source {
            frame
                .positioned
                .remove(&j["b"]["occurrence"].as_u64().ok_or_else(damaged)?);
        }
        // Preserve source solve order. The parent of a phase joint can already
        // have rotated, while a newly created child is still at identity.
        for j in source {
            let args = joint(j, &frame, occurrences, prefix, names)?;
            let reply = solve("joint.create", &args)?;
            let id = reply["joint"].as_u64().ok_or_else(damaged)?;
            ids.insert(j["id"].as_u64().ok_or_else(damaged)?, id);
            let child = j["b"]["occurrence"].as_u64().ok_or_else(damaged)?;
            if let Some(placement) = placements.get(&child) {
                frame.positioned.insert(child, placement);
            }
            if j["kind"] != "rigid" {
                let mut row = control(j, assembly);
                row["id"] = json!(id);
                row["actual"] = reply["name"].clone();
                joints.push(row);
            }
        }
    }
    for l in assembly["links"].as_array().into_iter().flatten() {
        let (id, args) = link(l, &ids, names, source)?;
        solve(id, &args)?;
    }
    Ok(Value::Array(joints))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn transforms_points_but_only_rotates_directions_inside_an_active_parent() {
        // 3 mm along local X inside a translated, quarter-turned component.
        let tree = json!({"active_path":[2,4,6],"components":[
            {"occurrences":[{"id":2,"transform":[[0,1,0,0],[-1,0,0,0],[0,0,1,0],[25,0,2,1]]}]},
            {"occurrences":[{"id":4,"transform":[[1,0,0,0],[0,1,0,0],[0,0,1,0],[3,0,0,1]]}]},
            {"occurrences":[{"id":6}]}
        ]});
        let frame = Frame::active(&tree).unwrap();
        let point =
            json!({"occurrence":0,"snap":{"type":"point","point":[1,0,0],"x":[1,0,0],"z":[0,0,1]}});
        let end = frame.endpoint(&point, &Ids::from([(0, 6)])).unwrap();
        assert_eq!(
            end,
            json!({"occurrence":6,"point":[25.,4.,2.],"x":[0.,1.,0.],"z":[0.,0.,1.]})
        );
        assert!(frame.endpoint(&point, &Ids::new()).is_err());
    }

    #[test]
    fn binds_joint_expressions_to_new_occurrences_and_local_parameters() {
        let source = json!({
            "kind":"revolute","name":"Wheel","flip":true,"angle":std::f64::consts::FRAC_PI_2,
            "a":{"occurrence":0,"snap":{"type":"frame","origin":[0,0,0],"x":[1,0,0],"z":[0,0,1]}},
            "b":{"occurrence":11,"snap":{"type":"point","point":[0,0,0],"z":[0,0,1]}},
            "offset_xy":[11,0],"offset":0,"values":[0],"limits":[[0,2.0]],
            "exprs":{"offset_x":"Radius*cos(30 deg)","values":["Turn"],"limits":[["0 deg","Turn + 90 deg"]]}
        });
        let names = Names::from([
            ("Radius".into(), "SP3_2_Radius".into()),
            ("Turn".into(), "SP3_2_Turn".into()),
        ]);
        let out = joint(
            &source,
            &Frame::default(),
            &Ids::from([(0, 4), (11, 9)]),
            "SP3_2_",
            &names,
        )
        .unwrap();
        assert_eq!(out["a"]["occurrence"], 4);
        assert_eq!(out["b"]["occurrence"], 9);
        assert_eq!(out["angle"], 90.);
        assert_eq!(out["offset_x"], "SP3_2_Radius*cos(30 deg)");
        assert_eq!(out["values"][0], "SP3_2_Turn");
        assert_eq!(out["limits"][0][1], "SP3_2_Turn + 90 deg");
    }

    #[test]
    fn distinguishes_motion_inputs_from_followers_and_parameter_driven_angles() {
        let a = json!({"links":[{"a":23,"b":24}]});
        assert_eq!(
            control(&json!({"id":23,"kind":"revolute"}), &a)["control"],
            "input"
        );
        assert_eq!(
            control(&json!({"id":24,"kind":"revolute"}), &a)["control"],
            "linked"
        );
        let shaft = control(
            &json!({"id":23,"kind":"revolute","exprs":{"values":["ShaftAngle"]}}),
            &a,
        );
        assert_eq!(shaft["control"], "parameter");
        assert_eq!(shaft["expression"], "ShaftAngle");
    }

    #[test]
    fn motion_links_convert_both_joint_units() {
        let source = [
            json!({"id":2,"kind":"slider"}),
            json!({"id":3,"kind":"revolute"}),
        ];
        let ids = Ids::from([(2, 42), (3, 43)]);
        let forward = json!({"a":2,"b":3,"ratio":0.125,"offset":std::f64::consts::FRAC_PI_2});
        let (_, turn) = link(&forward, &ids, &Names::new(), &source).unwrap();
        assert!((turn["ratio"].as_f64().unwrap() * std::f64::consts::TAU * 2. - 90.).abs() < 1e-9);
        assert_eq!(turn["offset"], 90.);
        let reverse = json!({"a":3,"b":2,"ratio":8.,"offset":2.5});
        let (_, travel) = link(&reverse, &ids, &Names::new(), &source).unwrap();
        assert!((travel["ratio"].as_f64().unwrap() * 90. - 4. * std::f64::consts::PI).abs() < 1e-9);
        assert_eq!(travel["offset"], 2.5);
    }

    #[test]
    fn links_use_only_new_joint_ids_and_allowlisted_commands() {
        let mut src = json!({"a":2,"b":11,"coupling":{"type":"gear","ra":10,"rb":"Module * 20","internal":true}});
        let ids = Ids::from([(2, 141), (11, 142)]);
        let names = Names::from([("Module".into(), "SP5_Module".into())]);
        let (id, args) = link(&src, &ids, &names, &[]).unwrap();
        assert_eq!(id, "joint.gear");
        assert_eq!(
            args,
            json!({"a":141,"b":142,"ra":10,"rb":"SP5_Module * 20","internal":true})
        );
        assert!(link(&src, &Ids::new(), &names, &[]).is_err());
        src["coupling"] = json!({"type":"screw","pitch":20,"reverse":true});
        let (id, args) = link(&src, &ids, &names, &[]).unwrap();
        assert_eq!(id, "joint.screw");
        assert_eq!(args, json!({"a":141,"b":142,"pitch":20,"reverse":true}));
        src["coupling"]["type"] = json!("delete");
        assert!(link(&src, &ids, &names, &[]).is_err());
    }
}
