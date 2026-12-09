document.addEventListener("DOMContentLoaded", function () {
    var wakeButton = document.getElementById("wakeButton");
    if (wakeButton) {
        wakeButton.addEventListener("click", function () {
            fetch("/api/wake", { method: "POST" });
            alert("sent wake to pico!");
        });
    }
});
