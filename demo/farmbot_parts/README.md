# FarmBot's 3D parts

The robot in the demo is drawn with FarmBot's own 3D parts, taken from the
[FarmBot web app](https://github.com/FarmBot/Farmbot-Web-App) (`public/3D`) at
commit `d1b7d2e`. They are under the MIT licence in [LICENSE](LICENSE), which
the demo also serves.

This is not an official FarmBot simulation model; FarmBot doesn't publish one.
`parts.json` holds the shapes only. The joints, motors and weights are ours, in
`demo/py/growmate_demo/scene.py`, and the weights are estimates.

What `convert.mjs` changes:

- places each part where the web app places it on a v1.7 Genesis XL
- removes detail smaller than about half a millimetre, and hidden surfaces
- pulls the aluminium beams out of FarmBot's cross-section drawings
- leaves out cables, tubes, belts, the camera and small stops

We assumed v1.7 because gh1's watering nozzle is a tool the head picks up; on
v1.9 it is fixed to the gantry. To change a part, edit `LAYOUT`, then:

    cd demo/farmbot_parts && npm ci && node convert.mjs
    cd ../.. && python demo/tools/build_assets.py
