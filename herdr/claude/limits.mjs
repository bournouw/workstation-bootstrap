// Writes Claude Code's rate limits where Herdr Power Tools' Agent Usage reads them
// (~/.claude/statusline/.usage-cache.json) and prints the week's reading as the statusline.
// From https://github.com/stefanoginella/herdr-powertools/blob/main/docs/usage.md
import { mkdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

const { five_hour: five, seven_day: week } = JSON.parse(readFileSync(0, "utf8")).rate_limits ?? {};
if (five || week) {
  const dir = join(homedir(), ".claude", "statusline");
  const file = join(dir, ".usage-cache.json");
  const reading = {};
  // Claude Code gives a percentage from 0 to 100 and the reset in seconds; the file wants milliseconds.
  if (week) Object.assign(reading, { sevenDay: Math.round(week.used_percentage), sevenDayResets: week.resets_at * 1000 });
  if (five) Object.assign(reading, { fiveHour: Math.round(five.used_percentage), fiveHourResets: five.resets_at * 1000 });
  try {
    mkdirSync(dir, { recursive: true });
    writeFileSync(`${file}.${process.pid}`, JSON.stringify(reading));
    renameSync(`${file}.${process.pid}`, file);
  } catch {}
}
console.log(week ? `week ${Math.round(week.used_percentage)}%` : "");
