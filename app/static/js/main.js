// MediStock UI interaction helpers

document.addEventListener("DOMContentLoaded", () => {
  const sidebarToggle = document.getElementById("sidebarToggle");
  const sidebar = document.getElementById("appSidebar");
  const backdrop = document.getElementById("sidebarBackdrop");

  if (sidebarToggle && sidebar) {
    const toggleSidebar = () => {
      sidebar.classList.toggle("show");
      if (backdrop) backdrop.classList.toggle("show");
    };
    sidebarToggle.addEventListener("click", toggleSidebar);
    if (backdrop) {
      backdrop.addEventListener("click", toggleSidebar);
    }
  }

  // Confirmation dialogs for destructive operations
  document.querySelectorAll("[data-confirm]").forEach((el) => {
    el.addEventListener("submit", (event) => {
      const msg = el.getAttribute("data-confirm") || "Are you sure you want to continue?";
      if (!window.confirm(msg)) {
        event.preventDefault();
      }
    });
  });

  // Loading state on form submission
  document.querySelectorAll("form[data-loading]").forEach((form) => {
    form.addEventListener("submit", () => {
      const btn = form.querySelector("button[type='submit']");
      if (btn && !btn.disabled) {
        const loadingText = form.getAttribute("data-loading") || "Processing...";
        btn.disabled = true;
        btn.innerHTML = `<span class="spinner-border spinner-border-sm me-2" role="status"></span>${loadingText}`;
      }
    });
  });

  // Password visibility toggle
  document.querySelectorAll("[data-toggle-password]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.getAttribute("data-toggle-password");
      const input = document.getElementById(targetId);
      if (!input) return;
      const isPassword = input.type === "password";
      input.type = isPassword ? "text" : "password";
      btn.innerHTML = isPassword ? '<i class="bi bi-eye-slash"></i>' : '<i class="bi bi-eye"></i>';
    });
  });
});
