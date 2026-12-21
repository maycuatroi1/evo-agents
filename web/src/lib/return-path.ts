const RETURN_PATH = /^\/(?![/\\])[\x21-\x7e]{0,2047}$/;

export function returnPath(value: string | string[] | undefined): string | null {
  return typeof value === "string" && RETURN_PATH.test(value) ? value : null;
}

export function loginHref(next: string | null): string {
  return next === null ? "/login" : `/login?${new URLSearchParams({ next }).toString()}`;
}
