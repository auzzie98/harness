// Child audio tools do not need provider or Harness control credentials.
export function sanitizedChildEnv(extra = {}) {
  const env = {...process.env, ...extra};
  for (const key of Object.keys(env)) {
    if (key === 'FAL_KEY' || /_(?:API_KEY|TOKEN)$/.test(key)) delete env[key];
  }
  return env;
}
