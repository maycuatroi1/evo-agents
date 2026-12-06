export type SizeUnit = "byte" | "kilobyte" | "megabyte" | "gigabyte" | "terabyte";

const UNITS: readonly SizeUnit[] = ["byte", "kilobyte", "megabyte", "gigabyte", "terabyte"];

export function sizeParts(bytes: number): { value: number; unit: SizeUnit } {
  let step = 0;
  while (step < UNITS.length - 1 && bytes >= 1024 ** (step + 1)) step += 1;
  return { value: bytes / 1024 ** step, unit: UNITS[step] };
}

export function shortHash(sha256: string, length = 12): string {
  return sha256.slice(0, length);
}

export function bundleFileName(name: string, version: number): string {
  return `${name}-v${version}.tar.gz`;
}
