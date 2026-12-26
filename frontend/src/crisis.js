// The safety check that runs in the browser before anything is sent. It needs no server.
import { createCrisisChecker } from './crisis-engine.js';
import { createWordModel } from './crisis-words.js';
import words from './crisis-words.json' with { type: 'json' };
import rules from './crisis-rules.json' with { type: 'json' };
import helplineFile from './helplines.json' with { type: 'json' };

const checker = createCrisisChecker(rules, helplineFile, createWordModel(words));

export const { checkText, buildAlert, possibleRisk, medicalCautionText } = checker;
export const { helplines } = helplineFile;
export const helplineById = (id) => checker.helplines[id];
