// Boot: read the query, build the lanes, wire the modules, open the socket.
import './state.js';
import './screensaver.js';
import { buildLanes } from './rain.js';
import './inspect.js';
import './clock.js';
import './chrome.js';
import { connect } from './socket.js';

buildLanes();
window.addEventListener('resize', buildLanes);
connect();
