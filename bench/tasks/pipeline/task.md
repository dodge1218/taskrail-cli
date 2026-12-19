# Task: get the four-stage pipeline to produce out/final.json

`stage1.py` to `stage4.py` are meant to be run in that order from the current directory; each reads the previous stage's file in `out/`.
Running all four should leave `out/final.json` with `{"total": 385, "ok": true}`. At the moment the pipeline fails somewhere. Find and fix the
bug (one stage is wrong; do not change the other stages' behavior), then run the whole pipeline again from stage 1 to confirm.
Edit only files in the current directory.
