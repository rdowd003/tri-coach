# How to read your training metrics

A field guide for `tri status` output and the numbers in your training database. Written for someone who doesn't have a sports science background but wants to know when to push and when to back off.

## The three numbers that matter most

When you run `tri status`, you'll see three numbers per sport (and overall): **CTL**, **ATL**, **TSB**.

These come from the Training Stress Score (TSS) model — the same one used by TrainingPeaks, intervals.icu, and most modern coaching platforms. The idea is simple: every workout has a "cost" (TSS), and your body responds to that cost in two timeframes — short and long.

### TSS — what a workout cost you

TSS is roughly "how much that workout taxed you." It's normalized so that one hour at your threshold (FTP for bike, threshold pace for run, CSS for swim) = 100 TSS.

Rough reference points:
- **30-50 TSS** — easy recovery session
- **50-80 TSS** — typical aerobic workout
- **80-120 TSS** — solid quality session or long endurance ride
- **120-180 TSS** — long bike (2-3 hours) or hard interval session
- **180+ TSS** — race day, or a workout you'll feel for several days

You don't need to memorize this. Just know: higher TSS = harder workout = more recovery needed.

### CTL — your fitness (long-term)

**Chronic Training Load.** A 42-day exponentially-weighted average of your daily TSS. Think of it as your fitness running average.

- Goes up when you train consistently over weeks
- Drops slowly when you stop (about 1-2 points per week of detraining)
- Higher CTL = more capacity to do work

Typical sprint triathlete CTL ranges:
- **0-20** — beginner / coming back from a break (where you are now after a winter gap)
- **20-40** — recreational triathlete in season
- **40-60** — competitive age-grouper in build phase
- **60-80** — serious age-grouper / front of pack
- **80+** — semi-pro territory; most age-groupers don't need to go here

**The key insight:** CTL going up too fast (>5-7 points/week sustained) almost always leads to injury or burnout. Slow and steady wins.

### ATL — your fatigue (short-term)

**Acute Training Load.** A 7-day exponentially-weighted average. Think of it as how tired you are right now.

- Spikes after hard days
- Drops within a few days of easy training
- Doesn't tell you anything in isolation — only matters relative to CTL

### TSB — your "form" or readiness

**Training Stress Balance** = CTL − ATL.

This is the headline number. It tells you whether you're fresh or fatigued.

| TSB | What it means | What to do |
|---|---|---|
| **+15 to +25** | Very fresh, race-ready | Race or test threshold |
| **+5 to +15** | Fresh, recovering well | Good day for quality or race-pace work |
| **−5 to +5** | Neutral, in normal training | Keep going as planned |
| **−10 to −5** | Mildly fatigued | OK during a build week, watch for cumulative |
| **−20 to −10** | Heavily fatigued | Consider easing up; useful in peak training but risky |
| **Below −25** | Overreaching | Back off. Most injuries happen here. |

**Race-week target: TSB +10 to +20.** That's what the taper is for.

### How they interact

A real example: you're training hard, CTL climbing nicely, then you do a big weekend (60 mile ride + long run + brick). Monday morning:
- CTL: 35 (slightly up from last week — good)
- ATL: 55 (way up from weekend)
- TSB: −20 (heavily fatigued)

This is normal. The pattern you want is **CTL trending up over weeks while TSB oscillates** between fresh and fatigued. The oscillation is training. The trend is fitness.

What you don't want: TSB stuck at −15 for 3 weeks while CTL stops climbing. That's overtraining without adaptation.

## How to use this day-to-day

**Morning check before a quality workout:**
- TSB > 0 → good to go, push the workout
- TSB −5 to 0 → fine, but stay disciplined on pacing
- TSB < −10 → consider swapping to recovery, especially if you also feel beat up

**End of week check:**
- Did CTL rise more than 5 points? You might be ramping too fast.
- Did CTL drop more than 2 points? You missed too much; look at what got skipped.
- Did TSB stay below −15 all week? You're stacking fatigue without recovery.

**The planner already handles most of this.** If your recent TSB is below −20, the periodizer cuts your weekly volume by 15% automatically. You don't need to do math — just notice the pattern when reviewing.

## Per-sport CTL (more important than overall)

You'll see `swim_ctl`, `bike_ctl`, `run_ctl` in status output. **These matter more than overall CTL.**

Why: overall CTL can be flat while one sport detrains. If your bike CTL drops 5 points over a month because you skipped indoor rides, you'll feel it on race day even though your overall number looks fine.

Watch the **weakest sport's CTL especially**. For you, that's swim. If swim CTL stays below 5 while bike and run climb, you're heading toward a known-bad race outcome.

## What metrics matter beyond TSS

TSS captures *load* well but misses some things. Watch these too:

### Resting HR (from Garmin wellness)
- **Day-over-day spike of 5+ bpm** = early sign of illness, accumulated fatigue, or alcohol/poor sleep
- **Trending up over a week** = you're not recovering. Back off.
- **Trending down over a month** = aerobic fitness improving (good)

### HRV (from Garmin wellness, if your watch supports it)
- **Drop of 10%+ from your rolling average** = stress (training, illness, life)
- More sensitive than resting HR for catching fatigue early
- One bad day doesn't matter; sustained drop does

### Sleep duration + quality
- This isn't in your DB yet but the Garmin sync pulls it
- Most strongly correlated with how you'll feel tomorrow
- Two bad nights in a row → halve tomorrow's intensity

### Subjective Feel / RPE (coming in Phase 1.5)
- Post-workout: "how hard was that on a 1-10 scale"
- If RPE is 8/10 on a workout you've done before at RPE 6/10, that's a fatigue signal
- More informative than HR data because it integrates everything you can't measure

## A simple weekly review

Friday or Sunday evening, look at:

1. **Did CTL go up, down, or stay flat?** (Trend matters more than the absolute number.)
2. **Was TSB ever below −20?** If yes, did I recover by week's end?
3. **Did swim CTL move?** (Or whichever your weak sport is.)
4. **Resting HR trend** this week vs last
5. **Any sessions I skipped?** Why?

If three of those answers are "concerning," the next week's plan should be lighter.

## What to ignore for now

- **Absolute TSS values across sports aren't comparable.** A 100-TSS swim doesn't tax you the same as a 100-TSS run. The model approximates this but isn't perfect.
- **Daily fluctuations in CTL.** It's a 42-day average; one day doesn't move it much.
- **Sport-specific scores like Garmin's "Training Load Focus."** They're proprietary and don't map cleanly to what you're tracking here.

## When in doubt

Two questions, asked honestly, beat any metric:

1. **Are you sleeping well?**
2. **Are you motivated to train?**

If both are yes, the numbers can be a bit ugly and you're probably fine. If both are no, the numbers can look great and you still need rest.

The metrics are guardrails, not gospel.
