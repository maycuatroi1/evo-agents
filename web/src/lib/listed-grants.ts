type Listed = { sandboxed?: boolean; archived?: boolean };

export function listedGrants<G extends Listed>(me: { show_sandbox?: boolean; grants: readonly G[] } | undefined | null): G[] {
  if (!me) return [];
  return me.grants.filter((grant) => !grant.archived && (me.show_sandbox || !grant.sandboxed));
}
