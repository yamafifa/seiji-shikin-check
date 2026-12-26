import './style.css';
import type { Screen } from './data';
import type { Donations } from './donation';
import rawDonations from './donations.json';
import { mount } from './mount';
import type { Reports } from './party';
import rawPolitical from './political.json';
import rawReports from './reports.json';
import raw from './screen.json';

const screen: Screen = raw;
const reports: Reports = rawReports;
const donations: Donations = rawDonations;
const political: Donations = rawPolitical;
const root = document.getElementById('app');
if (!root) throw new Error('画面を出す場所がありません');
mount(root, screen, reports, donations, political);
