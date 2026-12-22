import { spawnSync } from "node:child_process";
const [action, ...args] = process.argv.slice(2);
if (!["sample", "run"].includes(action)) throw new Error("Unknown experiment");
const result = spawnSync("python3", ["-m", "hybrid." + action, ...args], {
  stdio: "inherit",
});
if (result.error) throw result.error;
process.exitCode = result.status ?? 1;
