// Chart.js visualizations for MediStock Dashboard and Reports

function renderDashboardCharts(chartData) {
  if (!chartData || typeof Chart === "undefined") return;

  const categoryCanvas = document.getElementById("categoryStockChart");
  if (categoryCanvas) {
    new Chart(categoryCanvas, {
      type: "bar",
      data: {
        labels: chartData.categories.length ? chartData.categories : ["No Data"],
        datasets: [
          {
            label: "Available Units",
            data: chartData.category_quantities.length ? chartData.category_quantities : [0],
            backgroundColor: "rgba(13, 110, 253, 0.82)",
            borderColor: "#0b5ed7",
            borderWidth: 1,
            borderRadius: 6,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          y: { beginAtZero: true, grid: { color: "#f1f5f9" } },
          x: { grid: { display: false } },
        },
      },
    });
  }

  const stockCanvas = document.getElementById("stockStatusChart");
  if (stockCanvas && chartData.stock_counts) {
    new Chart(stockCanvas, {
      type: "doughnut",
      data: {
        labels: ["In Stock", "Low Stock", "Out of Stock"],
        datasets: [
          {
            data: chartData.stock_counts,
            backgroundColor: ["#0d9488", "#f59e0b", "#dc3545"],
            borderWidth: 2,
            borderColor: "#ffffff",
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { position: "bottom" } },
      },
    });
  }

  const expiryCanvas = document.getElementById("expiryStatusChart");
  if (expiryCanvas) {
    new Chart(expiryCanvas, {
      type: "doughnut",
      data: {
        labels: ["Valid (>60d)", "Expiring 31-60d", "Expiring <=30d", "Expired"],
        datasets: [
          {
            data: chartData.expiry_counts,
            backgroundColor: ["#198754", "#0dcaf0", "#ffc107", "#dc3545"],
            borderWidth: 2,
            borderColor: "#ffffff",
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { position: "bottom" } },
      },
    });
  }
}

function renderReportsCharts(analytics) {
  if (!analytics || typeof Chart === "undefined") return;

  const valCanvas = document.getElementById("reportCategoryValueChart");
  if (valCanvas) {
    new Chart(valCanvas, {
      type: "bar",
      data: {
        labels: analytics.category_labels.length ? analytics.category_labels : ["No Data"],
        datasets: [
          {
            label: "Stock Value",
            data: analytics.category_values.length ? analytics.category_values : [0],
            backgroundColor: "rgba(13, 148, 136, 0.82)",
            borderRadius: 6,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: { y: { beginAtZero: true } },
      },
    });
  }

  const moveCanvas = document.getElementById("reportMovementChart");
  if (moveCanvas) {
    new Chart(moveCanvas, {
      type: "doughnut",
      data: {
        labels: ["Incoming (IN)", "Outgoing (OUT)"],
        datasets: [
          {
            data: analytics.movement_in_out,
            backgroundColor: ["#0d6efd", "#0d9488"],
            borderWidth: 2,
            borderColor: "#ffffff",
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { position: "bottom" } },
      },
    });
  }
}
