import './style.css';
import type { Screen } from './data';
import { mount } from './mount';
import type { Reports } from './party';
import rawReports from './reports.json';
import raw from './screen.json';

const screen: Screen = raw;
const reports: Reports = rawReports;
const root = document.getElementById('app');
if (!root) throw new Error('画面を出す場所がありません');
mount(root, screen, reports);
