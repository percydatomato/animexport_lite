NM ANIMATION EXPORT TOOL - LITE (export animations to .blend, import them back into a ROM)
=========================================================================================
A copy of animexport with only the Export and Import tabs (no Textures / Models).

Load a WWF No Mercy ROM, browse its animations, tick the ones you want,
export each to a .blend - single wrestler or wrestling pair (A + B placed
the way the game places them). Needs: Windows python 3.x with numpy +
Pillow, and Blender (auto-detected, F:\SteamLibrary\...\Blender.exe,
Program Files and the .blend registry association are tried; Browse...
remembers your choice in animexport_settings.json).

RUN:  double-click run_animexport.bat   (or: python animexport.py)

GUI
---
ROM: Browse... loads the ROM and scans it (~1 s). Shows ROM name, md5 and
"5787 anims (2361 paired, 2520 named)". Non-NM ROMs are refused.

Animation list: id, frames (clipped to the header duration), end = header
end-pose type, turn = header turn (1024 = 360 deg, 512 = 180), name +
category from the ROM's [Move Names] move tables (blank when the data has
no name - never invented), partner = the other animation of the move
(attacker A / receiver B are file-adjacent: B = A + 1).
search box: id (hex) or name, Enter = filter; filter combo: all / has
partner (pair) / single. Click rows to tick them, click "sel" to tick all.

wrestler A / B: ROM wrestler records (record 2 = The Rock, the nmrig
default). B is used for the receiver in pair exports.

export mode:
  Single - one wrestler, one action per anim (a "stance" action is added
     too, as the hand pipeline does, for measuring and debug skinning).
     "all singles in ONE .blend" puts every selected anim in one file as
     one action each; otherwise NM_<id>[_name]_single.blend per anim.
  Pair   - A + B in one .blend. placement "auto" uses the move category
     from the ROM: "...Grapple..." -> proven grapple transform
     (x_A = yaw180 x_B + (-0.1, 0, -75.7) record space),
     "...Ground..." -> ground special (same facing, B ahead by
     PAIR_DZ = -128 record u, live-capture proven on People's Elbow;
     fks1 2026-12-02). If the category says nothing (irish whip, corner,
     turnbuckle dive, unpaired) you get Grapple / Ground / Free(yaw, x, y):
     Free places B in BLENDER units (1 = 100 cm) with yaw about Z.
  also _debug.blend: the debugskin colour variant (front bright/back dark
     per stance normal - twisted parts stand out).

output: folder is remembered. Files: NM_<id>[_name]_single.blend /
NM_<idA>_<idB>[_name]_pair.blend (pair A file id first).

EXPORT runs Blender headless in the background: progress bar + log (one
line per file, ok + path or the error), Cancel kills the current job,
Open folder opens the output.

CLI (everything the GUI does, for scripting):
  python animexport.py --rom R --anim 0x34C1 --mode single --out D
  python animexport.py --rom R --anim 0x34C1 --pair 0x34C2 --mode pair --out D
  python animexport.py --rom R --list --filter pair --search elbow
  extra: --recA 2 --recB 2 --placement auto|grapple|ground|free --yaw --tx
  --ty --dz --debug --one-blend NAME --blender PATH --nocache

IMPORT (the Import tab, or CLI): write an edited .blend back into a ROM.
Workflow: export -> edit in Blender (move BONEs / pose; keep both armature
OBJECTs where they are - a pure object slide is baked into the root motion,
a rotation/scale is refused) -> Import tab -> Analyze (shows roles, actions,
frame counts, ids, headers, Toki1; old blends without metadata ask for the
ids) -> pick the target ROM (default: the source ROM if found with matching
md5) + output path (never overwrites without asking) -> IMPORT.
The log then shows: rows per role, in place vs spliced (grew), header,
Toki1 kept/scaled (before/after half-frame values), the written ROM md5,
and the movecheck lines in plain words (FAIL/WARN/PASS). A failed movecheck
still writes the ROM but says so in red - then live-test.
  python animexport.py import --blend F.blend --rom R.z64 --out N.z64
     [--roles A,B] [--idA 0x34C1] [--idB 0x34C2] [--headerA 0x0600]
     [--toki1 keep|scale|impact] [--impact OLD,NEW] [--bins DIR]
     [--stock ORIG.z64] [--no-movecheck]
     [--force]
Frame count: taken from the action's frame range; over 125 frames is
refused (game limit). Longer anims are spliced at write time (everything
after them shifts, file table + CRC recomputed - how the approved AA ROM
was built); same/shorter are written in place (the tail is zeroed; the game
never reads rows past the header duration word).

Toki1 (sounds, impact shake, damage/reversal windows, replay point, hand
shapes - all timed in half frames) has three import options:
  keep Toki1              events stay on their original frames (default;
                          right when the timing did not change)
  scale Toki1 timings     every event moves with the new length - right when
                          the WHOLE move was made evenly faster/slower
  retime Toki1 to impact  pairs: finds where the defender lands in the old
                          and the new animation and moves every event with
                          0 -> 0, old landing -> new landing, old end -> new
                          end - right when only PART of the move was retimed
                          (e.g. a longer lift before the slam). The log shows
                          both landing frames; if the detection is wrong, give
                          them on the command line: --impact OLD,NEW. A single
                          animation (taunt, strike) has no defender: it falls
                          back to scale.
Retiming in Blender: Dope Sheet, select the keys (both rigs for a pair), S to
scale them (pivot = current frame at frame 1) or G to move the later keys;
then check the action's frame range (the import uses it as the length).
--bins writes <ID>.bin + movex.json ("anims"/"records" hex, beta moves
folder layout) next to the ROM output.
Export writes metadata (version, source ROM name/path/md5, mode, anim ids,
wrestler recs, frame counts, header words, Toki1 record, placement + rig/
action names + object stamps) into every .blend; the old blends still work
via the name fallback (B_* rig = role B, 0xNNNN action name = its id).


KNOWN LIMITS
- Import: only the 19-bone rigs this tool exports; actions must not overlap
  (one action per rig). Header end-pose type/turn are kept by default and
  must match the final pose (the game ends on NF-2; a standing end must
  equal the stance turned by the header turn) or movecheck warns/fails.
- The move tables count the STOCK frame count: lengthened moves play with
  the stock timing window unless the move record is also edited elsewhere.
- Pair placement proven for grapple + ground specials; other categories
  fall back to Grapple (a log line says what was used) - use Free.
- Repeat/3rd animations of a move are listed (role Repeat) but have no
  partner rule (B = A+1 only).
- No Mercy Plus V3 and non-NM ROMs are refused.
- Only the 19-bone NM skeleton (as the game).
- "stance" action is always exported with a single/pair (delete it if you
  do not want it; pair scripts already ignore it).

License: GPL-3.0 (see LICENSE). Credits and third-party notices: CREDITS.txt.
