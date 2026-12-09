/** @type {import('next').NextConfig} */
const config = {
  output: "standalone",
  poweredByHeader: false,
  // pdf.js reads its worker and fonts from its package at run time: keep it out of the server bundle.
  serverExternalPackages: ["unpdf"],
  // The MCP consent screen grants an assistant a person's access: no other site may frame it to trick a click.
  async headers() {
    return [
      {
        source: "/mcp/authorize",
        headers: [
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Content-Security-Policy", value: "frame-ancestors 'none'" },
        ],
      },
    ];
  },
};
export default config;
