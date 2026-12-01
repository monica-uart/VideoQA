VideoQA - automatic video defect finder
=======================================

HOW TO USE (window)
  1. Double-click VideoQA.exe
  2. Click "Add video files..." or "Add a folder..."
  3. (Optional) choose where to save the report. If empty, a "VideoQA_logs" folder is made next to the first video.
  4. Untick any checks you don't need (unticking "Audio language change" makes it much faster)
  5. Click "Start checking"
  6. When it finishes, click "Open report" or "Open sheet"

HOW TO USE (command line / batch)
  VideoQA.exe "D:\Videos\episode1.mp4" "D:\Videos\Season2" -o "D:\QA_logs"
  VideoQA.exe "D:\Videos" --skip language gender
  VideoQA.exe "D:\Videos" --per-video        (also one log per video)

WHAT YOU GET - ONE report for ALL the videos you checked
  VideoQA_report_<date>.log  - summary table of all videos, then every defect with its time
  VideoQA_report_<date>.csv  - ONE sheet for Excel: one row per defect, with the video name in column A
                               (videos with no defects -> "NO_DEFECTS", unreadable files -> "FAILED")
  The report is saved again after every video, so a long batch keeps what is finished.

DEFECTS IT LOOKS FOR
  MISSING_IMAGE    black / blank screen
  FROZEN_VIDEO     picture stuck for 3+ seconds
  VIDEO_BLUR       picture much less sharp than the rest of the video
  FRAME_FRAGMENT   broken frame, blocky squares, green/pink patches, half-drawn frame, decoder errors
  NO_AUDIO         no sound track, sound ends before the picture, long silent parts, mouth moving without voice
  AUDIO_LAG        voice cuts out mid-speech, clicks/pops, stutter (sound repeats itself)
  AUDIO_OVERLAP    two voices talking at the same time
  DOUBLE_BGM       two background songs at once, or the same music layered twice (echo)
  LANGUAGE_CHANGE  speech switches to a different language than the main one
  AUDIO_DELAY      voice is early/late compared to the lips (needs a visible face)
  GENDER_MISMATCH  speaking face looks male/female but the voice sounds the opposite (needs a visible face)

"(please check)" means the robot is guessing - a person should confirm it.
Confidence: 1.00 = very sure, 0.50 = unsure.

Keep the "models" and "ffmpeg" folders next to VideoQA.exe.
