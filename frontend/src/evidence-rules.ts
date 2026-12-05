export interface EvidenceLimits {
  readonly maxFiles: number;
  readonly maxFileBytes: number;
  readonly maxTotalBytes: number;
  readonly allowedTypes: readonly string[];
  readonly allowedExtensions: readonly string[];
}

export interface EvidenceFileInfo {
  readonly name: string;
  readonly size: number;
  readonly type: string;
}

const MIB = 1024 * 1024;

function megabytes(bytes: number): string {
  return `${Math.round((bytes / MIB) * 10) / 10} MB`;
}

function extensionOf(name: string): string {
  const dot = name.lastIndexOf(".");
  return dot === -1 ? "" : name.slice(dot).toLowerCase();
}

export function validateEvidenceSelection(
  files: readonly EvidenceFileInfo[],
  limits: EvidenceLimits,
): string[] {
  const problems: string[] = [];

  if (files.length > limits.maxFiles) {
    problems.push(`Attach at most ${limits.maxFiles} files.`);
  }

  let total = 0;
  for (const file of files) {
    total += file.size;
    if (file.size === 0) {
      problems.push(`"${file.name}" is empty.`);
    } else if (file.size > limits.maxFileBytes) {
      problems.push(`"${file.name}" is larger than ${megabytes(limits.maxFileBytes)}.`);
    }
    const typeAllowed = limits.allowedTypes.includes(file.type);
    const extensionAllowed = limits.allowedExtensions.includes(extensionOf(file.name));
    if (!typeAllowed || !extensionAllowed) {
      problems.push(`"${file.name}" must be a JPEG, PNG or PDF file.`);
    }
  }

  if (total > limits.maxTotalBytes) {
    problems.push(`The files together are larger than ${megabytes(limits.maxTotalBytes)}.`);
  }
  return problems;
}
