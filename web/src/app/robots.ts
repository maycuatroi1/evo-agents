import type { MetadataRoute } from "next";

import { PRODUCT_PATH } from "@/lib/config";

export default function robots(): MetadataRoute.Robots {
  return {
    rules: [
      {
        userAgent: "*",
        allow: ["/$", `${PRODUCT_PATH}$`, "/product/", "/_next/static/", "/icon.svg", "/apple-icon.png"],
        disallow: "/",
      },
    ],
  };
}
