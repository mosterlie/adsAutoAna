(function () {
  "use strict";
  var bd = document.getElementById("bd");

  function hint(text) {
    bd.innerHTML = "";
    var d = document.createElement("div");
    d.className = "hint";
    d.textContent = text;
    bd.appendChild(d);
  }

  function render(data) {
    bd.innerHTML = "";
    var cnt = document.createElement("div");
    cnt.className = "cnt";
    cnt.textContent = data.count;
    var unit = document.createElement("small");
    unit.textContent = "个 ASIN";
    cnt.appendChild(unit);
    bd.appendChild(cnt);

    var r1 = document.createElement("div");
    r1.className = "row";
    var l1 = document.createElement("span");
    l1.textContent = "当前 ASIN";
    var v1 = document.createElement("span");
    v1.className = "mono";
    v1.textContent = data.current || "-";
    r1.appendChild(l1);
    r1.appendChild(v1);
    bd.appendChild(r1);

    var r2 = document.createElement("div");
    r2.className = "row";
    var l2 = document.createElement("span");
    l2.textContent = "当前价格";
    var v2 = document.createElement("b");
    v2.textContent = data.price || "—";
    r2.appendChild(l2);
    r2.appendChild(v2);
    bd.appendChild(r2);

    if (data.category) {
      var r3 = document.createElement("div");
      r3.className = "row";
      var l3 = document.createElement("span");
      l3.textContent = "分类";
      var v3 = document.createElement("span");
      v3.className = "cat";
      v3.textContent = data.category;
      v3.title = data.category;
      r3.appendChild(l3);
      r3.appendChild(v3);
      bd.appendChild(r3);
    }

    var btn = document.createElement("button");
    btn.className = "btn";
    btn.textContent = "复制全部 ASIN（" + data.count + "）";
    btn.addEventListener("click", function () {
      var text = (data.asins || []).join("\n");
      var done = function () {
        btn.textContent = "已复制";
        setTimeout(function () { btn.textContent = "复制全部 ASIN（" + data.count + "）"; }, 1200);
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done, done);
      } else {
        var ta = document.createElement("textarea");
        ta.value = text;
        document.body.appendChild(ta);
        ta.select();
        try { document.execCommand("copy"); } catch (e) { /* ignore */ }
        ta.remove();
        done();
      }
    });
    bd.appendChild(btn);
  }

  chrome.tabs.query({ active: true, currentWindow: true }, function (tabs) {
    var tab = tabs && tabs[0];
    if (!tab || !tab.id) { hint("未找到当前标签页"); return; }
    chrome.tabs.sendMessage(tab.id, { type: "asin:summary" }, function (res) {
      if (chrome.runtime.lastError || !res || !res.ok) {
        hint("请在亚马逊商品详情页打开（/dp/xxx），页面右下角会自动显示面板。");
        return;
      }
      render(res);
    });
  });
})();
