# The plants and the soil

What the demo draws in the bed, in `models/`:

| Plant | Models | Shape from | Leaf picture from |
|---|---|---|---|
| Tomato, pepper, lettuce | 3 each | [Helios](https://github.com/PlantSimulationLab/PyHelios), a plant simulator | Helios |
| Basil | 2 | `species.py` | a photo |
| Spearmint | 1 | `species.py` | a scanned nettle leaf |
| Marigold | 3 | `species.py` | a photo (petals), the nettle leaf |
| Scallion | 3 | `species.py` | drawn in `atlas.py` |
| Nettle, the weed in the game | 3 | `species.py` | the scanned nettle leaf |

Sources and licences are in [CREDITS.txt](CREDITS.txt), which the demo also
serves. Helios's leaf photos are under the LGPL ([HELIOS-LICENSE.txt](HELIOS-LICENSE.txt)).

These are not measured models of gh1's plants. All are young plants, at most
18 cm tall, because the robot's tools pass over the bed at about 19 cm. Fruit
and flowers are there so you can tell the plants apart.

MuJoCo never sees the models. Its scene has a plain post for each plant, as tall
as the model the page draws there, and `demo/tests` checks both.

To change a plant, edit `species.py`, then (Python 3.10 or newer):

    python -m venv venv-plants
    venv-plants/Scripts/python -m pip install -r demo/plants/requirements.txt
    venv-plants/Scripts/python demo/plants/build.py      # about 25 seconds
    python demo/tests/test_plants.py
    python demo/tools/build_assets.py

The first build downloads the photos and checks each against a fixed hash.
