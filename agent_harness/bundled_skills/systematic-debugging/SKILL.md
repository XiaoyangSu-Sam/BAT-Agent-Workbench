---
name: systematic-debugging
description: "Agentlab adaptation of Superpowers for tracing a failure, testing its likely cause, and verifying a requested fix using workspace evidence."
---

# Systematic debugging

Agentlab adapts Jesse Vincent's four-phase Superpowers workflow for local source files, logs and tests. Use it when a test fails, output is wrong, or an integration behaves unexpectedly. [Upstream Skill](https://github.com/obra/superpowers/blob/22f0b463e7a5e579904dd6211a520321035526f7/skills/systematic-debugging/SKILL.md)

## 1. Locate the failure

Record the smallest known input, expected result, actual result, and how often the symptom occurs. Read the first relevant error in context. Identify whether the observation came from this workspace, a supplied log, or the user's report. Follow the failing value through its callers until you can name the first boundary where actual and expected behavior diverge.

## 2. Compare with a working case

Find a similar input, test, or call path that succeeds. Compare the data, code, configuration and ordering that could affect both paths. Cite the file, symbol or log line that shows each material difference. For an intermittent failure, record the observed frequency and conditions.

## 3. Test one explanation

State one possible cause and predict an observation that would distinguish it from another explanation. Change one condition at a time. Agentlab can read and search workspace files, inspect a local diff, and run an existing project check when its runner is available. If the current evidence cannot distinguish the explanations, identify the smallest missing observation and leave the cause open. After repeated failed attempts, revisit the boundary and its assumptions with the user.

## 4. Verify a requested fix

For a diagnosis, report the evidence and which explanation it supports. For a repair, first capture the original failure in a focused case. Make the smallest change that addresses the supported cause, replay the same case, and check the neighboring behavior that could regress. Report the input, expected and observed outcomes, and which checks you actually ran. Label evidence supplied by someone else with its source. If a required runner or target environment is unavailable, record which check remains pending.
