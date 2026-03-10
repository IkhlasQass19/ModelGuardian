export const count = (n: number, noun: string) => `${n} ${noun}${n === 1 ? "" : "s"}`;
export const human = (value: string) => value.replaceAll("_", " ").replaceAll("-", " ").replaceAll(":", " · ");
export const pct = (value: number | null | undefined) => value == null ? "—" :
  new Intl.NumberFormat("en", { style: "percent", maximumFractionDigits: 1 }).format(value);
export const ms = (value: number | null | undefined) => value == null ? "—" :
  `${new Intl.NumberFormat("en", { maximumFractionDigits: 1 }).format(value)} ms`;
export const time = (value: string) => {
  const date = new Date(value);
  return Number.isNaN(+date) ? "—" : new Intl.DateTimeFormat("en-GB", {
    month:"short", day:"2-digit", hour:"2-digit", minute:"2-digit", timeZone:"UTC"
  }).format(date);
};
export type Tone = "neutral" | "green" | "amber" | "red" | "blue";
export function tone(value: string): Tone {
  switch (value) {
    case "promoted": return "green";
    case "awaiting_approval": return "amber";
    case "rolled_back": case "failed": case "rejected": return "red";
    case "canary": case "training": return "blue";
    default: return "neutral";
  }
}
