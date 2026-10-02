// Isolated manual UI fixture. No Twitch requests, model calls, or dataset writes.
// Serves the built UI, so build it first: `npm run build` in frontend/.
// node tests/preview_training.cjs path/to/an/existing/local/preview.mp4
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const media = path.resolve(process.argv[2]);
const dist = path.join(__dirname, '../../frontend/dist');
const TYPES = {'.js': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml',
  '.jpg': 'image/jpeg', '.mp4': 'video/mp4'};
const labels = [];
const clips = Array.from({length: 12}, (_, index) => ({
  candidate_id: `fixture-${index}`, url: '/fixture.mp4', duration_s: 40,
  event_time: '0:01:00', quick_preview: {start: 4, end: 16},
}));
const vod = {
  run_id: 'fixture', vod_id: 'fixture', title: 'Тест интерфейса · разметка не сохраняется в датасет',
  status: 'ok', clips, candidates: {}, labels,
  selection: {mode: 'active12', pool_count: 40, model_available: true, unfilled_quotas: {}},
  context: {twitch: {status: 'disabled'}},
};
http.createServer((req, res) => {
  if (req.url === '/fixture.mp4') {
    const size = fs.statSync(media).size;
    const match = req.headers.range?.match(/^bytes=(\d+)-(\d*)$/);
    const start = match ? Number(match[1]) : 0;
    const end = match?.[2] ? Math.min(Number(match[2]), size - 1) : size - 1;
    res.writeHead(match ? 206 : 200, {
      'Content-Type': 'video/mp4', 'Content-Length': end - start + 1, 'Accept-Ranges': 'bytes',
      ...(match ? {'Content-Range': `bytes ${start}-${end}/${size}`} : {}),
    });
    fs.createReadStream(media, {start, end}).pipe(res); return;
  }
  if (req.url === '/training' || req.url === '/') {
    // The page resumes a job remembered in sessionStorage — point it at the fixture.
    const html = fs.readFileSync(path.join(dist, 'index.html'), 'utf8').replace(
      '<head>', '<head><script>sessionStorage.setItem("peakclipTrainingJob","fixture");</script>',
    );
    res.writeHead(200, {'Content-Type': 'text/html; charset=utf-8'}); res.end(html); return;
  }
  const file = path.join(dist, decodeURIComponent(req.url.split('?')[0]));
  if (!req.url.startsWith('/api/') && file.startsWith(dist + path.sep) && fs.existsSync(file)) {
    res.writeHead(200, {'Content-Type': TYPES[path.extname(file)] || 'application/octet-stream'});
    res.end(fs.readFileSync(file)); return;
  }
  res.setHeader('Content-Type', 'application/json');
  if (req.url === '/api/training/stats') { res.end('{}'); return; }
  if (req.url === '/api/training/jobs' && req.method === 'POST') {
    res.end(JSON.stringify({job_id: 'fixture'})); return;
  }
  if (req.url === '/api/training/jobs/fixture') {
    res.end(JSON.stringify({status: 'done', total: 1, current_index: 1, vods: [vod]})); return;
  }
  if (req.url === '/api/training/runs/fixture/annotations' && req.method === 'POST') {
    let body = '';
    req.on('data', chunk => { body += chunk; });
    req.on('end', () => {
      labels.splice(0, labels.length, ...JSON.parse(body).ratings);
      vod.labels_submitted = true;
      res.end(JSON.stringify({saved: labels.length, dataset: {
        labels: labels.filter(row => row.review_status === 'graded').length,
        invalid: labels.filter(row => row.review_status === 'invalid').length, vods: 1,
      }}));
    }); return;
  }
  res.writeHead(404); res.end('{}');
}).listen(8421, '127.0.0.1', () => console.log('Isolated training UI: http://localhost:8421/training'));
