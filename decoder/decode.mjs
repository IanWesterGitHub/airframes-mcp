// airframes-mcp decoder bridge: reads a JSON array of {label, text, sublabel?} on stdin,
// writes a JSON array of decode results (same order) on stdout. Uses Airframes'
// open-source decoder (@airframes/acars-decoder, MIT).
import { MessageDecoder } from '@airframes/acars-decoder';

const decoder = new MessageDecoder();
let input = '';
process.stdin.setEncoding('utf8');
process.stdin.on('data', (c) => { input += c; });
process.stdin.on('end', () => {
  let msgs = [];
  try { msgs = JSON.parse(input || '[]'); } catch (e) {
    process.stdout.write(JSON.stringify({ error: `bad input: ${e.message}` }));
    return;
  }
  const out = msgs.map((m) => {
    try {
      const r = decoder.decode({ label: m.label || '', sublabel: m.sublabel, text: m.text || '' });
      return {
        decoded: !!r.decoded,
        decoder: r.decoder ? { name: r.decoder.name, level: r.decoder.decodeLevel } : null,
        description: r.formatted ? r.formatted.description : null,
        items: r.formatted && Array.isArray(r.formatted.items)
          ? r.formatted.items.map((i) => ({ label: i.label, value: i.value, code: i.code })) : [],
        remaining: r.remaining && r.remaining.text ? r.remaining.text : null,
      };
    } catch (e) {
      return { decoded: false, error: String(e && e.message || e) };
    }
  });
  process.stdout.write(JSON.stringify(out));
});
