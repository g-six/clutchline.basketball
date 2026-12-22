import { execFileSync } from "node:child_process";
import { pathToFileURL } from "node:url";

const types = ["g5.xlarge", "g6.xlarge", "g6e.xlarge"];

export function offerings(region, aws) {
  const rows = JSON.parse(aws(
    "ec2", "describe-instance-type-offerings",
    "--location-type", "availability-zone",
    "--filters", "Name=instance-type,Values=" + types.join(","),
    "--query", "InstanceTypeOfferings[].[InstanceType,Location]",
    "--output", "json",
  ));
  return types.flatMap(type => rows
    .filter(([name, zone]) => name === type && zone.startsWith(region) &&
      /^[a-z]$/.test(zone.slice(region.length)))
    .map(([, zone]) => zone).sort().map(zone => ({ type, zone })));
}

export function gpuPools(choices) {
  const typesByZone = new Map();
  for (const { type, zone } of choices) {
    if (!typesByZone.has(zone)) typesByZone.set(zone, new Set());
    typesByZone.get(zone).add(type);
  }
  const groups = [[]];
  for (const type of new Set(choices.map(({ type }) => type))) {
    groups.push(...groups.map(group => [...group, type]));
  }
  // AWS may try any combination of a configured instance type and subnet.
  const candidates = groups.slice(1).map(types => ({
    types,
    zones: [...typesByZone]
      .filter(([, offered]) => types.every(type => offered.has(type)))
      .map(([zone]) => zone)
      .slice(0, 3),
  }));
  return candidates.sort((left, right) =>
    right.types.length * right.zones.length - left.types.length * left.zones.length ||
    right.zones.length - left.zones.length,
  )[0];
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  const regions = process.argv.slice(2);
  for (const region of regions.length ? regions : ["us-west-2"]) {
    const aws = (...args) => execFileSync("aws", [...args, "--region", region, "--no-cli-pager"],
      { encoding: "utf8", stdio: ["ignore", "pipe", "inherit"] }).trim();
    try {
      const choices = offerings(region, aws);
      console.log(region, choices.length ? choices.map(c => c.type + "@" + c.zone).join(", ") : "No compatible GPU offered");
      if (!choices.length) continue;
      const quota = aws("service-quotas", "get-service-quota", "--service-code", "ec2",
        "--quota-code", "L-3819A6DF", "--query", "Quota.Value", "--output", "text");
      console.log("G/VT Spot quota (vCPUs)", quota, Number(quota) >= 4 ? "· check unused capacity" : "· need at least 4");
    } catch {
      console.error("Could not finish the read-only checks for", region);
      process.exitCode = 1;
    }
  }
}
