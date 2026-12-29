import assert from "node:assert/strict";
import test from "node:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { createServer } from "vite";

test("the missing page names every key and always offers a way home", async () => {
  const server = await createServer({ server: { middlewareMode: true, hmr: false, ws: false, watch: null }, appType: "custom", ssr: { noExternal: ["react-router"] } });
  globalThis.document = { documentElement: { dataset: { theme: "light" } } };
  try {
    const { default: NotFound } = await server.ssrLoadModule("/src/error/NotFoundPage.jsx");
    const { MemoryRouter } = await server.ssrLoadModule("react-router");
    const html = renderToStaticMarkup(createElement(MemoryRouter, { initialEntries: ["/nope"] }, createElement(NotFound)));
    assert.match(html, /<h1>This page isn’t here\.<\/h1>/);
    assert.equal(html.match(/aria-label="4"/g).length, 2);
    assert.match(html, /aria-label="0, with Copycat hiding inside"/);
    assert.match(html, /href="\/"[^>]*>Go home</);
    assert.doesNotMatch(html, /Go back/);
  } finally {
    delete globalThis.document;
    await server.close();
  }
});
