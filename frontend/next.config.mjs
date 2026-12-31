/** Static export: the Python backend serves the built files, so there is one origin and no Node server in production. */
export default { output: "export", images: { unoptimized: true }, devIndicators: false };
