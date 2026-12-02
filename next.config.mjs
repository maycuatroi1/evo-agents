/** @type {import('next').NextConfig} */
const config = {
  output: "standalone",
  poweredByHeader: false,
  // pdf.js reads its worker and fonts from its package at run time: keep it out of the server bundle.
  serverExternalPackages: ["unpdf"],
};
export default config;
