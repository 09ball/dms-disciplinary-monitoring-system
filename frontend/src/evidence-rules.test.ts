import assert from "node:assert/strict";
import test from "node:test";

import { validateEvidenceSelection, type EvidenceLimits } from "./evidence-rules.js";

const MIB = 1024 * 1024;
const limits: EvidenceLimits = {
  maxFiles: 5,
  maxFileBytes: 5 * MIB,
  maxTotalBytes: 25 * MIB,
  allowedTypes: ["image/jpeg", "image/png", "application/pdf"],
  allowedExtensions: [".jpg", ".jpeg", ".png", ".pdf"],
};

const jpeg = (name: string, size = 1000) => ({ name, size, type: "image/jpeg" });

test("accepts a normal selection", () => {
  const files = [jpeg("a.jpg"), { name: "b.PDF", size: 2000, type: "application/pdf" }];
  assert.deepEqual(validateEvidenceSelection(files, limits), []);
});

test("accepts no files at all (evidence is optional)", () => {
  assert.deepEqual(validateEvidenceSelection([], limits), []);
});

test("rejects a sixth file", () => {
  const files = Array.from({ length: 6 }, (_, i) => jpeg(`f${i}.jpg`));
  assert.deepEqual(validateEvidenceSelection(files, limits), ["Attach at most 5 files."]);
});

test("accepts exactly five files", () => {
  const files = Array.from({ length: 5 }, (_, i) => jpeg(`f${i}.jpg`));
  assert.deepEqual(validateEvidenceSelection(files, limits), []);
});

test("rejects a file just over 5 MB but accepts one of exactly 5 MB", () => {
  assert.deepEqual(validateEvidenceSelection([jpeg("ok.jpg", 5 * MIB)], limits), []);
  assert.deepEqual(validateEvidenceSelection([jpeg("big.jpg", 5 * MIB + 1)], limits), [
    '"big.jpg" is larger than 5 MB.',
  ]);
});

test("rejects an empty file", () => {
  assert.deepEqual(validateEvidenceSelection([jpeg("empty.jpg", 0)], limits), ['"empty.jpg" is empty.']);
});

test("rejects a combined size over 25 MB", () => {
  const files = Array.from({ length: 5 }, (_, i) => jpeg(`f${i}.jpg`, 5 * MIB));
  assert.deepEqual(validateEvidenceSelection(files, limits), []);
  files.push(jpeg("extra.jpg", 1));
  assert.deepEqual(validateEvidenceSelection(files, limits), [
    "Attach at most 5 files.",
    "The files together are larger than 25 MB.",
  ]);
});

test("rejects a disallowed type or extension, including a mismatched pair", () => {
  const html = { name: "page.html", size: 10, type: "text/html" };
  const renamed = { name: "script.jpg", size: 10, type: "text/html" };
  assert.deepEqual(validateEvidenceSelection([html], limits), ['"page.html" must be a JPEG, PNG or PDF file.']);
  assert.deepEqual(validateEvidenceSelection([renamed], limits), ['"script.jpg" must be a JPEG, PNG or PDF file.']);
});
