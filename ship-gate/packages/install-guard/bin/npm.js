#!/usr/bin/env node
import { run } from "../lib/guard.js";

const code = await run("npm", process.argv.slice(2));
process.exit(code);
