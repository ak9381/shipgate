---
name: video-editing
description: Cut, join and tidy the 1 to 2 minute demo video with FFmpeg. Use after the screen and phone recordings exist and before upload.
---

<!--
  Lean adaptation of skills/video-editing from Everything Claude Code (ECC),
  https://github.com/affaan-m/ECC/blob/4adeee6732a12d1540f49a4d50a38ce8c97f9a53/skills/video-editing/SKILL.md
  MIT Licence, Copyright (c) 2026 Affaan Mustafa. See .claude/ECC-LICENSE.
  Kept: the "edit real footage, do not generate" idea and the FFmpeg commands.
  Dropped: Remotion, ElevenLabs, fal.ai and VideoDB layers (paid or not needed for a 2 minute screen demo).
-->

# Video editing with FFmpeg

Edit real footage. Do not generate it. The demo must show the real product, with the model labelled as it truly is.

## Plan the cut first
The demo is 1 to 2 minutes. Write the cut list as `start,end,label` lines before touching a tool. The script is in `docs/handover/08-build-plan-and-runbook.md`.

## Cut by timestamp
```bash
ffmpeg -i raw.mp4 -ss 00:00:12 -to 00:00:31 -c copy segments/hold.mp4
```
`-c copy` is fast but cuts on keyframes. If a cut is off, re-encode that segment: drop `-c copy`.

## Batch cut from a list
```bash
mkdir -p segments
# cuts.txt: start,end,label
while IFS=, read -r start end label; do
  ffmpeg -i raw.mp4 -ss "$start" -to "$end" -c copy "segments/${label}.mp4"
done < cuts.txt
```

## Join the segments
```bash
for f in segments/*.mp4; do echo "file '$PWD/$f'"; done > concat.txt
ffmpeg -f concat -safe 0 -i concat.txt -c copy assembled.mp4
```

## Fast proxy for review
```bash
ffmpeg -i raw.mp4 -vf "scale=960:-2" -c:v libx264 -preset ultrafast -crf 28 proxy.mp4
```

## Audio
```bash
# even out the voice level
ffmpeg -i assembled.mp4 -af loudnorm=I=-16:TP=-1.5:LRA=11 -c:v copy final.mp4
# find dead air to trim
ffmpeg -i assembled.mp4 -af silencedetect=noise=-30dB:d=2 -f null - 2>&1 | grep silence
```

## Principles
1. Edit, do not generate.
2. Structure before style. Get the story right, then polish.
3. FFmpeg is the backbone: boring, exact, repeatable.
4. Taste is the last layer. You make the final call.
5. Check the upload limits on the Hack2skill dashboard before you export. Do not assume a size or format.
