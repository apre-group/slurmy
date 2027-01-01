// The workflow editor. Each part is a file of its own, holding its functions and what it remembers.
// The parts are started in this order, because listeners for the same event run in the order they are added.
import {startProgress} from './editor-progress.js';
import {startSolverList, startSorting} from './editor-solver-list.js';
import {startBuilds} from './editor-builds.js';
import {openWorkflow, completeOpening} from './editor-open.js';
import {startCopying} from './editor-copy.js';
import {startBrowsing} from './editor-browse.js';
import {startStatus} from './editor-status.js';
import {startCores} from './editor-cores.js';
import {startSolverLinks} from './editor-solver-links.js';
import {startChecks} from './editor-checks.js';
import {startBatches} from './editor-batches.js';
import {startSteps, startUnsaved} from './editor-steps.js';

startProgress();
startSolverList();
startBuilds();
openWorkflow();
startCopying();
completeOpening();
startBrowsing();
startStatus();
startCores();
startSolverLinks();
startChecks();
startBatches();
startSteps();
startSorting();
startUnsaved();
