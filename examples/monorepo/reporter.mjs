// Keep only the information needed to demonstrate the Node.js adapter.
export default async function* reporter(events) {
  const results = [];
  for await (const { type, data } of events) {
    if (type === "test:pass" || type === "test:fail") {
      const { name, skip, todo } = data;
      results.push({ type, data: { name, skip, todo } });
    }
  }
  yield JSON.stringify(results, null, 2) + "\n";
}
