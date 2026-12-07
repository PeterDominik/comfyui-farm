// Inputs that are not images (decision 0264): a geometry file, a cache, a camera, or any other
// file a workflow takes by its extension. What the Submit form says of such a field (its
// placeholder and what it takes), its line under "Will write" before submitting, and its row in
// a job's details. The workflow's schema says `type: "file"`, with `file_takes` (geometry,
// cache, camera, file) and `accepts` (its extensions); a plan's `files` and a job's
// `info.files` hold each as the farm resolved it.
//
// And geometry a job wrote (decision 0265): cameras, point clouds, meshes and caches, each a row
// in the job's details with what the farm recorded of it (geometryRows, from the `geometry`
// entry of the job's outputs.artifacts).
//
// These touch no page and return plain text, which index.html escapes, so node runs them alone
// (tests/test_dashboard_files.py).
"use strict";

// A path as an artist would type one, for the field's placeholder.
function filePlaceholder(p) {
  const ext = (p.accepts || [])[0] || "usd", at = "/rdo/shows/…/";
  if (p.file_takes === "cache")
    return `${at}body.${ext}, or one file a frame: ${at}body.%04d.${ext} 1001-1100`;
  return at + ({ geometry: "garment", camera: "camera" }[p.file_takes] || "file") + "." + ext;
}

// What the field takes, after its own help: "Takes .usd, .obj or .ply".
function fileHint(p) {
  const a = (p.accepts || []).map(x => "." + x);
  if (!a.length) return p.help || "";
  const takes = "Takes " + (a.length === 1 ? a[0] : a.slice(0, -1).join(", ") + " or " + a[a.length - 1]);
  return [p.help, takes].filter(Boolean).join(" · ");
}

// One resolved input as a line: "cloth.usd, 1.2 MB", "body.%04d.obj, frames 1001-1100, 3.4 GB".
// From a plan (name, size) or a job's info (filename, bytes): both say first and last.
function fileLine(f) {
  if (!f) return "none";
  const frames = f.first == null ? "" : f.first === f.last ? `frame ${f.first}` : `frames ${f.first}-${f.last}`;
  return [f.name || f.filename, frames, f.size || fileSize(f.bytes)].filter(Boolean).join(", ");
}

// 1536 -> "1.5 KB", as the manager says sizes (fileio/files.py).
function fileSize(n) {
  if (n == null) return "";
  let size = Number(n);
  for (const unit of ["bytes", "KB", "MB", "GB"]) {
    if (size < 1024 || unit === "GB")
      return unit === "bytes" ? `${Math.floor(size)} bytes` : `${size.toFixed(1)} ${unit}`;
    size /= 1024;
  }
  return "";
}

// A job's file inputs for its details: [[label, path as artists see it, with a cache's frames]].
function fileRows(info, labels) {
  const posix = info.files_posix || {};
  return Object.entries(info.files || {}).filter(([, f]) => f).map(([name, f]) => {
    const frames = f.first == null ? "" : f.first === f.last ? ` ${f.first}` : ` ${f.first}-${f.last}`;
    return [(labels || {})[name] || name, (posix[name] || f.farm_path) + frames];
  });
}

// A job's geometry outputs for its details: [[what it is, its path as artists see it (a per-frame
// one's pattern), what the farm recorded of it]], e.g. ["Point cloud", "/rdo/…/plate.geotest_v001.cloud.ply",
// "8 points · 1 unit = 0.1 m · Y up · 1.2 KB"].
function geometryRows(artifact) {
  const roles = { camera: "Camera", points: "Point cloud", mesh: "Mesh", cache: "Cache" };
  const many = (n, one) => `${Number(n).toLocaleString("en-US")} ${one}${n === 1 ? "" : "s"}`;
  return (artifact.outputs || []).map(o => {
    const notes = [];
    if (o.frames) notes.push(`${many(o.count, "file")}, frames ${o.frames}`);
    else if (o.first != null) notes.push(o.first === o.last ? `frame ${o.first}` : `frames ${o.first}-${o.last}`);
    if (o.points != null) notes.push(many(o.points, "point"));
    if (o.faces != null) notes.push(many(o.faces, "face"));
    if (o.meters_per_unit != null) notes.push(`1 unit = ${o.meters_per_unit} m`);
    if (o.up_axis) notes.push(`${o.up_axis} up`);
    if (o.fps != null) notes.push(`${o.fps} fps`);
    if (o.bytes != null) notes.push(fileSize(o.bytes));
    for (const f of o.also_posix || o.also || []) notes.push("with " + String(f).split("/").pop());
    if (o.note) notes.push(o.note);
    return [roles[o.role] || o.role || "Geometry", o.file_posix || o.file, notes.join(" · ")];
  });
}
