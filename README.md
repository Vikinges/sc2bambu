# sc2bambu

Turn a coloured [SolidCraft](https://github.com/tangency-labs/solidcraft) 3MF export into a
Bambu Studio project that is ready for multi-colour printing.

## Why

SolidCraft writes the colour of every body into its 3MF export (`appearance.assign`).
Bambu Studio does not turn that into a multi-colour print:

| SolidCraft export | What Bambu Studio does |
|---|---|
| one object per body (default) | gives each body its own filament, but loads them as separate objects and arranges them apart on the bed — a logo no longer sits on its base |
| one object with parts (`objects: component`) | keeps the parts together, but puts every part on filament 1 |

`sc2bambu` writes a Bambu Studio project instead:

- all bodies stay together as **parts of one object**, exactly where the design put them;
- every distinct colour gets **its own filament slot**, in order of first appearance;
- every part is **assigned to the slot of its colour**.

The project carries no printer, process or filament presets, so Bambu Studio keeps the
ones you have selected.

## Usage

Python 3.9+ and nothing else.

```
python sc2bambu.py design.3mf            # writes design.bambu.3mf
python sc2bambu.py design.3mf -o out.3mf
python sc2bambu.py design.3mf --separate # one object per 3MF build item
python sc2bambu.py design.3mf --bed 90,90  # A1 mini bed centre
```

It prints which colour belongs in which filament slot:

```
design.bambu.3mf
  filament 1: #FFFFFF
  filament 2: #000000
```

Open the result in Bambu Studio and put matching filaments in those slots (or sync them
from your AMS).

## Exporting from SolidCraft

Colour the bodies, then export to 3MF — from the app, or headless:

```
solidcraft-cli run --in design.sc --out design.3mf
python sc2bambu.py design.3mf
```

Both 3MF layouts SolidCraft writes (per body, and per component) work.

## Limits

- Slot colours are not written into the project: writing them means writing full printer
  and filament presets, which would replace the ones you have selected. The tool prints
  the colours instead.
- One colour per body. Colour painted on single faces is not carried over.
- Tested with Bambu Studio 2.x and SolidCraft 0.67.

## Tests

```
python -m unittest discover -s tests
```

## License

MIT
