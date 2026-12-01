# Symmetry — IngeTrazo Plugin

![version](https://img.shields.io/badge/version-1.0-blue)
![IngeTrazo](https://img.shields.io/badge/IngeTrazo-0.6.4.2-green)
![license](https://img.shields.io/badge/license-GPL--3.0--or--later-orange)
![python](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)

**One reference line. Any plane you want. Six symmetry modes.**

Symmetry reflects, repeats and spins a group around a line you draw — and,
unlike a plain mirror tool, it lets you say **which plane that line belongs
to**. That single choice is what makes the same reference line usable for a
flat drawing, a tilted panel and a 3D block without guessing.

> *Draw the axis once, name its plane, and build the whole pattern in one
> undoable step.*

<img width="596" height="346" alt="Symmetry" src="https://github.com/user-attachments/assets/340dd1d6-fb44-4402-9974-6453a0fc86a8" />

---

## Why a plane, and not just a line?

A reflection needs a **mirror plane**, not a line. A line alone does not say
which way the copy should flip: the same axis can reflect left/right,
up/down, or at any angle in between.

Symmetry makes the plane explicit:

- The **reference line always lies in the reference plane**.
- You name that plane by its **normal axis** — **X**, **Y** or **Z**.
- The **mirror plane** is the plane that contains the line and is
  perpendicular to the reference plane.
- An **angle** turns the normal around the line, tilting the plane to any
  orientation that still contains the line.

No hidden geometry scan, no invented plane from three random corners. If you
want a specific mirror, you can state it exactly.

---

## The plane in one picture

For a reference line along **Y** at `x = 0`, `z = 0`:

| `Plane normal` | Reference plane | Mirror plane | Radial / Star turn around |
|:--:|:--:|:--:|:--:|
| **X** | YZ | **XY** — a copy at `z = +1` goes to `z = -1` | X |
| **Z** | XY | **YZ** — a copy at `x = +1` goes to `x = -1` | Z |
| **Y** | — (parallel to the line) | nearest valid plane | nearest valid axis |

Tilt it with the angle:

```
Plane normal Z, angle 90° around a Y line  →  normal X
```

so `Z + 90°` and `X` describe the same mirror plane, and every angle in
between gives a plane you could not name with a world axis alone.

### Auto — when you do not want to think about it

**Auto** reads the geometry instead:

- a **flat drawing** uses the plane it actually lies in;
- a **3D block** has no drawing plane, so Auto uses the axis closest to the
  world axes — the block turns instead of appearing frozen;
- a plane is only accepted when **all** points lie on it, which is why a
  solid no longer gets a fake plane through three of its corners.

Pick **X**, **Y** or **Z** whenever the result must follow an exact plane.

---

## Quick start

1. Draw or select the **reference line** — a loose Edge, or a group made only
   of collinear lines.
2. Press **Use selected line as reference**.
3. Select the **group(s) to copy**.
4. Choose a **mode**, the number of copies, and the **Plane normal** (plus an
   angle if the plane is tilted).
5. Press **CREATE SYMMETRY**.

The result is created already selected. The whole operation — copies,
conversions, erased references — is **one undo step**.

---

## Modes

| Mode | What it does | Plane matters because |
|---|---|---|
| **Mirror** | One reflection across the line. | The copy flips through the mirror plane. |
| **Radial** | `N` copies at `360°/N` around the chosen centre. | Every copy rotates **inside** the reference plane. |
| **Star** | Mirrors half a point, then repeats the pair `N` times. | The mirrored half and the rotations share one plane. |
| **Glide** | A row along the line; odd copies are mirrored. | The alternating copies flip through the same plane. |
| **Ring** | `N` copies around the **line itself**. | The line is the axis; plane controls are hidden. |
| **Helix** | A ring that also advances by **Spacing** per copy. | Same as Ring, with a step along the line. |

### Centre of rotation

For **Radial** and **Star** the centre can be the reference line's
**midpoint**, **start** or **end**. The turn happens around the plane's
normal through that point, so the copies never leave the plane.

### Spacing

**Glide** and **Helix** use **Spacing along the line (m)**. Glide marches
copies along the axis; Helix adds the same advance to each turn of the ring.

---

## Reference line

The reference can be:

- a **loose Edge** in the document, or
- a **group made only of collinear lines**.

Bent or branched groups are rejected, so an accidental sketch outline cannot
silently become an axis. When more than one valid line is selected, a small
dialog lets you pick the reference.

---

## Copies as components

Enable **Copies as components** to make the symmetry a real component
pattern:

- the selected group becomes **one definition**;
- every copy is an **instance** that shares that definition;
- editing one instance updates all of them and the original;
- selecting several groups nests them into **one container component**
  instead of one component per group.

Move and Rotate then compose the instance matrix (cheap), and *Make Unique*
splits a single copy when you need it independent. With the option off, the
copies are ordinary groups holding baked geometry — the classic behaviour.

---

## Keeping and erasing the source

| Option | Effect |
|---|---|
| **Keep original groups in the document** | Off: the source is replaced by the result, which already includes the original position. On: the source stays and the result holds only the new copies. |
| **Erase reference group(s)** | Removes the line-only group(s) used as reference. Shown in **Mirror** only. |
| **Erase reference line** | Removes the reference itself: a loose Edge is deleted, a line-only group is removed. Shown in **every** mode. |

All of these run inside the same history step as the copies.

---

## Installation

Copy `symmetry.py` into the per-user plugin directory:

| System | Folder |
|---|---|
| **Windows** | `%APPDATA%\ingetrazo\plugins\` |
| **Linux / macOS** | `$XDG_DATA_HOME/ingetrazo/plugins/` — usually `~/.local/share/ingetrazo/plugins/` |

Restart IngeTrazo, then open **Extensions → Symmetry…**.

No extra dependencies: the plugin uses only IngeTrazo's own API and the
Python that ships with the application.

---

## Compatibility

- **Tested with IngeTrazo 0.6.4.2.**
- Uses the public plugin API (`setup(app)`, panels and menu actions) plus the
  history and group helpers that ship with the application.
- If a build has no component commands, the **Copies as components** option
  is disabled instead of failing.

---

## Good to know

- The reference line is only an **axis**: it is never part of the result.
- The **plane normal must not be parallel to the line**; if it is, the plugin
  falls back to the nearest valid perpendicular so a plane still exists.
- **Auto** is the safe default. Choose **X / Y / Z** when the pattern must
  align with the model, and add an angle for a tilted plane.
- Everything is undoable with a single **Ctrl+Z**, including the reference
  erase and the component conversion.

---

## License

**GPL-3.0-or-later**

```
SPDX-License-Identifier: GPL-3.0-or-later
```

This plugin is free software: you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version.

It is distributed in the hope that it will be useful, but **without any
warranty**; without even the implied warranty of merchantability or fitness
for a particular purpose. See the GNU General Public License for more
details: <https://www.gnu.org/licenses/gpl-3.0.html>.
