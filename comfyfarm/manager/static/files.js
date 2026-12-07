// Inputs that are not images (decision 0264): a geometry file, a cache, a camera, or any other
// file a workflow takes by its extension. What the Submit form says of such a field (its
// placeholder and what it takes), its line under "Will write" before submitting, and its row in
// a job's details. The workflow's schema says `type: "file"`, with `file_takes` (geometry,
// cache, camera, file) and `accepts` (its extensions); a plan's `files` and a job's
// `info.files` hold each as the farm resolved it.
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
    if (size < 1024 || unit === "GB") return unit === "bytes" ? `${Math.floor(size)} bytes` : `${size.toFixed(1)} ${unit}`;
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
