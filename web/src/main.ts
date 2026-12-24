import './style.css';
import type { Screen } from './data';
import raw from './screen.json';
import { mount } from './view';

const screen: Screen = raw;
const root = document.getElementById('app');
if (!root) throw new Error('画面を出す場所がありません');
mount(root, screen);
