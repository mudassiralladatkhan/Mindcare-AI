// Browser-side deterministic crisis safety check (zero network dependency).
import { createCrisisChecker } from './crisis-engine.js';
import { createWordModel } from './crisis-words.js';
import words from './crisis-words.json';
import rules from './crisis-rules.json';
import helplineFile from './helplines.json';

const checker = createCrisisChecker(rules, helplineFile, createWordModel(words));

export const { checkText, buildAlert, possibleRisk, medicalCautionText } = checker;
export const { helplines } = helplineFile;
