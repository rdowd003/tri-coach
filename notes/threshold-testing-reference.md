# How to compute your training thresholds

Reference for after a testing week. Walks through each of the three tests, what to look up in Garmin Connect, the formula, and how to update `athlete.yaml`.

Re-test recommended every **6–8 weeks** during the season, or sooner if a workout consistently feels off (too easy or too hard for the prescribed zones).

---

## Run threshold (from 5K time trial)

### What you're computing
`threshold_run_pace_sec_per_km` — your sustainable threshold pace in seconds per kilometer. Used by the planner to set tempo, threshold, and easy paces.

### Where to find the numbers in Garmin Connect
1. Open the activity (Connect mobile or web).
2. Find your **Avg Pace** for the 5K effort. If you pressed lap at the start and end of the TT, this is the lap's avg pace. Otherwise estimate from splits — the 5K segment of the run, not warmup/cooldown.

### Formula
```
5K_total_time_sec = your 5K time in seconds (e.g. 21:30 → 1290)
threshold_run_pace_sec_per_km = (5K_total_time_sec / 5) + 9
```

The `+9` adjusts 5K race pace down to sustainable threshold pace (≈ +15 sec/mile).

### Example
- 5K in **21:30** → 1290 sec total
- 1290 / 5 = **258 sec/km** (your 5K race pace per km)
- 258 + 9 = **267 sec/km** threshold pace (= 4:27/km, or roughly 7:09/mile)

### Update `athlete.yaml`
```yaml
thresholds:
  threshold_run_pace_sec_per_km: 267
  threshold_run_last_tested: 2026-05-25
```

### Optional: HR threshold
- Look up **Avg HR** for the last 10–15 minutes of the TT. That's a reasonable proxy for `threshold_hr`.
- Update `threshold_hr` and `max_hr` if you got a new peak HR reading.

---

## CSS (swim threshold)

### What you're computing
`css_pace_sec_per_100m` — your Critical Swim Speed in seconds per 100 meters. Drives all swim threshold work.

### Where to find the numbers
Garmin Connect → swim activity → **Lengths** tab (or Laps).

You need two numbers:
- **400m time** — total time for the first all-out effort
- **200m time** — total time for the second all-out effort

If you pressed lap on the watch between the two TTs, they appear as separate intervals. If not, read the per-length splits and add them up for each TT segment.

### Formula
```
css_sec_per_100m = (400_time_sec - 200_time_sec) / 2
```

### Example
- 400 in **7:00** (= 420 sec)
- 200 in **3:20** (= 200 sec)
- (420 - 200) / 2 = **110 sec/100m** (= 1:50/100m CSS)

### Update `athlete.yaml`
```yaml
thresholds:
  css_pace_sec_per_100m: 110
  css_last_tested: 2026-05-27
```

### Math shortcut
If you don't want to do it by hand, [SwimSmooth's CSS calculator](https://www.swimsmooth.com/css) takes the two times and outputs CSS directly.

---

## FTP (bike threshold power)

### What you're computing
`ftp_w` — your Functional Threshold Power in watts. Used for all bike intensity zones.

### Two protocols, your choice

**Option A: 20-minute outdoor TT** (the scheduled workout)
- Best for outdoor cycling, but needs a flat road or steady climb you can hold for 20 min uninterrupted
- Get: **Avg Power** for the 20-min main set lap
- Compute: `ftp_w = round(avg_power * 0.95)`
- Example: 230W avg → **FTP = 218W**

**Option B: Ramp test on the Kickr** (easier indoors)
- Use Zwift's Ramp Test workout or any ramp protocol
- Get: **Best 1-min Avg Power** from the activity (shown in Garmin Connect stats)
- Compute: `ftp_w = round(best_1min_power * 0.75)`
- Example: 290W peak 1-min → **FTP = 218W**

Both protocols typically land within ~5W of each other. Pick whichever fits the day.

### Where to find Best 1-min Avg Power in Garmin Connect
- Activity detail page → **Peak Power Curves** or **Power** stats panel
- Look for "1 min" peak. Web version is easier than mobile for this.

### Update `athlete.yaml`
```yaml
thresholds:
  ftp_w: 218
  ftp_last_tested: 2026-05-29
```

### Optional
- Update `threshold_hr` from avg HR during the last 5 min of the TT (or the last successful minute of the ramp)

---

## After updating thresholds

Once all three `last_tested` dates are populated in `athlete.yaml`:

```bash
# Recompute historical TSS with the new threshold values
tri metrics rebuild

# Generate a real plan now that thresholds exist
tri plan-next-week
```

The next plan won't be a testing week. You'll see actual phase-based training:
- 2 quality sessions in base phase (vs 0 during testing)
- Power/pace targets in workout files resolve to your real numbers instead of placeholders

---

## When to re-test

- **Scheduled:** every 6–8 weeks during build/peak phases. The planner doesn't currently force this — you have to update `last_tested` dates to whatever date you re-tested on, and it'll trigger a testing-week next time those values get more than 8 weeks stale (logic for that auto-trigger is planned for Phase 2).
- **Unscheduled triggers:**
  - A workout consistently feels too easy → fitness has improved past your tested threshold
  - A quality workout you've done before now feels impossibly hard → fatigue, undertraining, or you set the threshold too aggressively
  - Coming back from 2+ weeks off → re-test before resuming structured work
  - Big body composition change (weight loss/gain >5%) → power-to-weight shifts

## A note on accuracy

These protocols are field tests, not lab tests. Expect:
- **±3–5%** variance between tests on consecutive days (sleep, nutrition, weather all matter)
- **Run pace** is generally the most consistent
- **CSS** is sensitive to pool temperature, crowdedness, and your stroke that day
- **FTP** can swing by 10W if you're under-fueled or under-rested

Don't agonize over the precision. The numbers are good enough to set training zones for 6–8 weeks. If you re-test and they shift by less than ~5%, just average them and move on.
