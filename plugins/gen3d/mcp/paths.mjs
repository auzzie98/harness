/**
 * Confines tool-supplied file paths to the project directory (plus GEN3D_EXTRA_PATH_ROOTS).
 */
import { lstat, open, realpath } from 'node:fs/promises';
import path from 'node:path';

const IMAGE_KEYS = new Set(['image_path', 'concept_image_path', 'label_image_path']);
const IMAGE_EXTS = new Set(['.png', '.jpg', '.jpeg', '.webp']);
const OUTPUT_EXTS = new Set(['.glb', '.gltf', '.fbx', '.obj', '.stl', '.usd', '.usda', '.usdc', '.blend']);

// Resolve symlinks of the deepest existing ancestor; the rest does not exist yet.
async function realTarget(file) {
  try {
    return await realpath(file);
  } catch (err) {
    if (err.code !== 'ENOENT') throw err;
    const parent = path.dirname(file);
    return parent === file ? file : path.join(await realTarget(parent), path.basename(file));
  }
}

async function allowedRoots() {
  const extra = (process.env.GEN3D_EXTRA_PATH_ROOTS || '').split(path.delimiter).filter(r => path.isAbsolute(r));
  return Promise.all([process.cwd(), ...extra].map(r => realTarget(path.resolve(r))));
}

async function looksLikeImage(file) {
  const handle = await open(file, 'r');
  try {
    const { buffer } = await handle.read(Buffer.alloc(12), 0, 12, 0);
    return buffer.subarray(0, 4).equals(Buffer.from([0x89, 0x50, 0x4e, 0x47])) ||
      buffer.subarray(0, 3).equals(Buffer.from([0xff, 0xd8, 0xff])) ||
      (buffer.toString('latin1', 0, 4) === 'RIFF' && buffer.toString('latin1', 8, 12) === 'WEBP');
  } finally {
    await handle.close();
  }
}

export async function confinePath(key, value) {
  const resolved = path.resolve(value);
  const info = await lstat(resolved).catch(() => null);
  if (key === 'output_path') {
    if (info?.isSymbolicLink()) throw Error(`${key} must not be a symlink.`);
    if (!OUTPUT_EXTS.has(path.extname(resolved).toLowerCase())) {
      throw Error(`${key} must end in one of: ${[...OUTPUT_EXTS].join(', ')}`);
    }
  }
  const real = await realTarget(resolved);
  const inside = (await allowedRoots()).some(root => {
    const rel = path.relative(root, real);
    return rel !== '..' && !rel.startsWith(`..${path.sep}`) && !path.isAbsolute(rel);
  });
  if (!inside) {
    throw Error(`${key} is outside the project directory. Copy the file into the project or add its folder to GEN3D_EXTRA_PATH_ROOTS.`);
  }
  if (IMAGE_KEYS.has(key)) {
    if (!IMAGE_EXTS.has(path.extname(real).toLowerCase()) || (info && !(await looksLikeImage(real)))) {
      throw Error(`${key} must be a PNG, JPEG, or WebP image.`);
    }
  }
  return resolved;
}
