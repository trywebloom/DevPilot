document.addEventListener("DOMContentLoaded", async () => {
  try {
    const [healthResponse, configResponse] = await Promise.all([
      fetch("/api/health"),
      fetch("/api/config")
    ]);
    console.log("DevPilot backend:", await healthResponse.json());
    console.log("DevPilot config:", await configResponse.json());
  } catch (error) {
    console.error("DevPilot connection error:", error);
  }
});
