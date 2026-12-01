#!/usr/bin/env node
import { run } from "../lib/guard.js";

const code = await run("npx", process.argv.slice(2));
process.exit(code);
