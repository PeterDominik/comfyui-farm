# NNNN. GNM v4: a head fitted to a plate and one made from a seed, as processes

Date: 2026-12-25. Status: accepted.

## Context

Peter asked (25 December 2026) for Google's GNM v4 and GNM Head Prediction on the farm. What they are, at the commit used
here ([google/GNM](https://github.com/google/GNM), `69a73d4e`, 21 December 2026):

- **GNM v4** is a parametric human: a fixed quad mesh moved by a person's 253 identity numbers and 383 expression
  numbers. The head has 17,821 points; the body, a preview of 21 December, 37,105 and 64 joints.
- **GNM Head Prediction** (17 December 2026) fits that head to pictures. One network places 729 landmarks (GLR), another
  guesses the head from one picture (GMR), and a fitter in JAX moves the head onto the landmarks. A small network turns
  the expression into the 68 OpenXR blendshapes.
- Code and weights are Apache-2.0. Google describes the training data as captures of people who consented and synthetic
  renders.
- The networks are TFLite files, run on the CPU by default. The fitter is meant for a GPU. TensorFlow is asked for only
  to open the blendshape network. It is not a ComfyUI node.

## Decision

- **Two processes in one environment, `gnm`**, Linux only as `kimodo` and `actionmesh` are: `gnm_head_fit` (task Motion)
  and `gnm_shape`. The second gets a task of its own, **Geometry**: it makes a mesh with no plate, which no task said.
- **Production may use them**: every model is tagged `apache-2.0`, which `production-cleared-licences` takes.
- **The run follows GNM's own examples**, with its own presets. What is the farm's:
  - the weights come from the weights folder (0283), and nothing is downloaded by a job;
  - the small landmark model searches the frame for the face, as the large one would take minutes on a CPU;
  - a frame with no face starts from its neighbours' pose, so that it doesn't drag them when the shot is smoothed;
  - LiteRT, which runs the other networks, stands in for TensorFlow while the blendshape module is imported.
- **The head is written in the camera's space with the camera at the origin**, since a fit knows nothing of the set.
  Under a shot's own matchmove camera it lands where the actor was. A lens that is given is kept; without one GNM works
  one out, and the job warns that size and distance are then a guess.
- **A cache of points, not a rig.** It is exact, any DCC reads it, and the neutral head, the blendshapes table and GNM's
  own numbers come beside it for whoever wants to rig or drive something.
- **The farm's arrays take UVs with seams**: `face_uvs`, one a face's corner, written as a USD's `faceVarying` `st`. One
  a point, all they took before, can't hold GNM's UDIM layout, where a point on a seam is in two pieces.
- **A matte only to pick a person.** The box around it is kept and the rest greyed out: cutting the person's outline
  would show the networks an edge that isn't there.

## Consequences

- Tested on a CPU with Google's own code: its landmark, guess and fitter steps ran whole through this process, for one
  image and for a 12-frame shot with frames that had no face. The head was the V3 model, which has V4's points and
  numbers, and stand-ins that knew the answer took the networks' place. The fitted landmarks came back within 0.25 of a
  pixel, and the head about 5 cm out in depth at 90 cm with the lens known, as one camera can't tell size from distance.
- Unproven: Google's V4 weights and networks, a GPU, how long the landmark models take on a CPU, and the body.
- Not built: several people or several cameras in one job, posing the body, textures, and GNM's OpenXR head.
