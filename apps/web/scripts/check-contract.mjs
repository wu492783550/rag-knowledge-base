import { readFile } from 'node:fs/promises';
import openapiTS, { astToString } from 'openapi-typescript';

const schema = new URL('../../../packages/contracts/openapi.json', import.meta.url);
const target = new URL('../src/api/generated/schema.d.ts', import.meta.url);
const generated = astToString(await openapiTS(schema));
const committed = await readFile(target, 'utf8');
// CLI adds a generated-file header; compare the generated declaration body.
const normalize = value => value.replace(/^\/\*\*[\s\S]*?\*\/\s*/, '').replace(/\r\n/g, '\n').trim();
if (normalize(committed) !== normalize(generated)) {
  throw new Error('Generated API types are stale. Run npm run generate:api.');
}
console.log('Generated API types match OpenAPI.');
