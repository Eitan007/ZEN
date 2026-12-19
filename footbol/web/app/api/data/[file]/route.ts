import { promises as fs } from "node:fs";
import path from "node:path";
import { get } from "@vercel/blob";
import { NextResponse } from "next/server";

export const dynamic = "force-dynamic";

const ALLOWED_FILES = new Set(["dashboard.json", "site.json", "backtest.json"]);

function blobKey(file: string): string {
  const prefix = (process.env.ZEN_DATA_PREFIX || "zen-data").replace(/^\/+|\/+$/g, "");
  return `${prefix}/${file}`;
}

async function localDocument(file: string): Promise<unknown> {
  const source = path.join(process.cwd(), "public", "data", file);
  return JSON.parse(await fs.readFile(source, "utf8"));
}

export async function GET(
  _request: Request,
  context: { params: Promise<{ file: string }> },
) {
  const { file } = await context.params;
  if (!ALLOWED_FILES.has(file)) {
    return NextResponse.json({ error: "Unknown data file." }, { status: 404 });
  }

  try {
    let document: unknown;
    if (process.env.BLOB_READ_WRITE_TOKEN) {
      // The store is private. Use the Blob SDK so it sends the read token.
      // Fetching blob.url directly does not authenticate a private Blob.
      const blob = await get(blobKey(file), {
        access: "private",
        useCache: false,
      });
      if (!blob) throw new Error("Blob file was not found.");
      const response = new Response(blob.stream);
      document = await response.json();
    } else {
      document = await localDocument(file);
    }
    return NextResponse.json(document, {
      headers: { "Cache-Control": "no-store, max-age=0" },
    });
  } catch {
    return NextResponse.json(
      { error: "This data file is not published yet." },
      { status: 404, headers: { "Cache-Control": "no-store, max-age=0" } },
    );
  }
}
