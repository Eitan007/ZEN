import { put } from "@vercel/blob";
import { NextResponse } from "next/server";

export const dynamic = "force-dynamic";

const ALLOWED_FILES = new Set(["dashboard.json", "site.json", "backtest.json"]);

function blobKey(file: string): string {
  const prefix = (process.env.ZEN_DATA_PREFIX || "zen-data").replace(/^\/+|\/+$/g, "");
  return `${prefix}/${file}`;
}

export async function POST(request: Request) {
  const expected = process.env.FOOTBOL_SYNC_TOKEN;
  const supplied = request.headers.get("authorization")?.replace(/^Bearer\s+/i, "");
  if (!expected || supplied !== expected) {
    return NextResponse.json({ error: "Not authorised." }, { status: 401 });
  }
  if (!process.env.BLOB_READ_WRITE_TOKEN) {
    return NextResponse.json(
      { error: "Vercel Blob is not connected to this deployment." },
      { status: 503 },
    );
  }

  try {
    const raw = await request.text();
    if (raw.length > 12_000_000) {
      return NextResponse.json({ error: "Payload is too large." }, { status: 413 });
    }
    const body = JSON.parse(raw) as { files?: Record<string, unknown> };
    if (!body.files || typeof body.files !== "object" || Array.isArray(body.files)) {
      return NextResponse.json({ error: "The files object is required." }, { status: 400 });
    }

    const uploaded: string[] = [];
    for (const [file, document] of Object.entries(body.files)) {
      if (!ALLOWED_FILES.has(file)) {
        return NextResponse.json({ error: `File is not allowed: ${file}.` }, { status: 400 });
      }
      const value = JSON.stringify(document);
      await put(blobKey(file), value, {
        // The connected Vercel Blob store is private. The site reads these
        // files through /api/data/[file], so the Blob URLs do not need to be public.
        access: "private",
        addRandomSuffix: false,
        allowOverwrite: true,
        contentType: "application/json",
      });
      uploaded.push(file);
    }
    return NextResponse.json({ ok: true, files: uploaded });
  } catch (error) {
    console.error("Vercel Blob publish failed", error);
    return NextResponse.json(
      { error: "Vercel Blob could not save the data." },
      { status: 503 },
    );
  }
}
