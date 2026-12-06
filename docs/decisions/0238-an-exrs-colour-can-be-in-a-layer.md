# 0238. An EXR's colour can be in a layer

Date: 2026-12-05. Status: accepted.

## Context

The farm converts an EXR input with oiiotool and `--ch R,G,B`. oiiotool fills a channel it does
not find with 0 and only warns, so a file without those names would come out black. The farm
therefore reads the EXR's header first: plain R, G, B are asked for as they are, one grey channel
is copied into all three, and anything else fails the job before a GPU is used.

On 5 December Peter fed a published Houdini render to the farm from the ComfyFarm node, and both
jobs failed: "ai_snowman.1001.exr has no R, G, B or single grey channel (it has rgba.A, rgba.B,
rgba.G, rgba.R)". The render names its image inside a layer, `rgba.R`, with no plain R, G, B.
Nuke reads the layer called `rgba` as the image itself (`rgba.red` is `R` there), so the same file
looks like any other in Nuke, and an artist has no reason to expect the farm to differ.

## Decision

- **An EXR with no plain R, G, B and no grey channel is read by its layer.** A layer is what
  stands before a channel name's last dot, and it counts when it has R, G and B (in any case).
- **The layer called `rgba` is the image**, as Nuke reads it, whatever other layers the file has.
- **Without one, the only layer that has colour is the image.** A file that holds one colour
  layer and nothing else can mean nothing else.
- **Several colour layers and none called `rgba` fail the job.** The message names the layers and
  says what to write: plain R, G, B, or a layer called `rgba`. The farm does not guess from names
  such as beauty or C: no file has shown that it should.
- **What converted before converts the same.** Plain R, G, B and a grey channel are looked for
  first, in that order, as they were. Only files the farm refused are read now.
- **The channels are asked for by the names the file gives them** (`--ch R=rgba.R,G=rgba.G,B=rgba.B`),
  and oiiotool's warning for a channel it does not find still fails the job.
- **No setting.** It turns a refusal into a read, and there is no second way to read such a file.

## Consequences

- A Houdini render goes to the farm as a Nuke render does, as a placeholder's publish or as a
  path.
- The rule is the texture maps' too (`fileio/outputs.py` uses the same function): a map saved
  with its colour in one layer is read.
- A file with one colour layer was refused and is now read. The tests that used a lone `diffuse`
  layer to stand for a file with no colour use a normals pass now, which has none.
- Alpha is still not read: the conversion takes R, G and B only.
- A multi-part EXR is read by its first part, as before. A render that keeps its image in a later
  part is not helped by this.
- Tested with the real oiiotool on files it made with Houdini's channel names, not on Peter's
  file. Should a Rodeo render name its image in another layer beside other colour layers, the job
  fails and names them, and the rule gets that name.
