// Local demo only (`npm run demo`): the dev server with the published data of the live
// site, so the pages have a real forecast without the release files. Never part of a build.
import { defineConfig, mergeConfig } from "vite";

import base from "./vite.config.js";

export default mergeConfig(base, defineConfig({
  // the demo must not count as visits of the live site
  plugins: [{
    name: "demo-no-analytics",
    transformIndexHtml: {
      order: "post",
      handler: (html) => html.replace(/<script>[^\n]*cloudflareinsights[^\n]*<\/script>/, ""),
    },
  }],
  server: {
    proxy: {
      "^/data/scores/": { target: "https://meteoverdict.cz", changeOrigin: true },
      // the data page lists and previews the published files
      "^/api/": { target: "https://meteoverdict.cz", changeOrigin: true },
    },
  },
}));
