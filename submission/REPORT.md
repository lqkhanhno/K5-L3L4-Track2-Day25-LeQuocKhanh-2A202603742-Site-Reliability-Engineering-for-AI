# Báo cáo Day 25 — SRE cho dịch vụ LLM

**Lê Quốc Khanh · 2A202603742**

**Máy đo** Intel Core i5-1035G1, 4 lõi vật lý và 8 luồng, Windows 11 25H2 (build 26200), CPython 3.12.10 AMD64. Tất cả phép thử dùng provider mock trên localhost và seed 25.

## Phần A — SLI, SLO và baseline

**A1.** SLI khả dụng là số request HTTP 200 chia tổng số request, gồm cả request bị từ chối hoặc timeout trong mẫu. Mục tiêu là 99% trong 30 ngày. SLI latency là tỷ lệ request thành công nhận token đầu trong 800 ms, theo dõi bằng p95 TTFT của các request HTTP 200. TTFT gồm thời gian chờ admission, hàng đợi và các lần gọi trước token đầu. TPOT đo khoảng cách trung bình giữa các token sau token đầu. Người dùng có thể phải đợi lâu để thấy chữ đầu dù phần còn lại được sinh nhanh. Chỉ số good rate yêu cầu cùng lúc HTTP 200 và TTFT ≤ 800 ms trên tổng request.

**A2.** Bản starter đo p95 203,0 ms trong **results/before/baseline.json**. Với policy cuối, lọc HTTP 200 từ **results/baseline.requests.jsonl**, sắp xếp TTFT và lấy phần tử ở chỉ số bắt đầu từ 0 là min(n − 1, ⌊0,95 × n⌋). Mẫu có 136 request thành công trên 137 request. Chỉ số 129 cho 172,0 ms, khớp **results/baseline.json**. Cùng lượt đo, availability là 99,27%, good rate 99,27% và p95 TPOT 9,10 ms/token. Có thể nối request log với **results/baseline.spans.jsonl** bằng correlation_id và trace_id.

**A3.** Cửa sổ 30 ngày có 43.200 phút. Budget 1% tương đương 432 phút lỗi toàn phần ở lưu lượng đều. Ở 300 request/phút, tổng là 12.960.000 request và budget là **129.600 request lỗi**. Khi lưu lượng thay đổi, budget khả dụng tính theo request.

## Phần B — Resilience dưới chaos

**B1.** Mỗi ô là success rate / p95 TTFT của request 200 (ms) / số lượt gọi provider trên mỗi request. Dấu “—” nghĩa là mẫu thiếu request HTTP 200. Đường dẫn trong bảng tính từ **results/**.

| Thay đổi và tệp số đo | errors | outage | ratelimit |
|---|---:|---:|---:|
| Starter, before/chaos.json | 76,81% / 172,0 / 1,000× | 0,00% / — / 1,000× | 85,19% / 219,0 / 1,000× |
| Status tạm thời, còn 1 lượt/model, b1-status/chaos.json | 76,81% / 172,0 / 1,000× | 0,00% / — / 1,000× | 85,19% / 204,0 / 1,000× |
| Thêm backoff và jitter, còn 1 lượt/model, b2-jitter/chaos.json | 76,81% / 171,0 / 1,000× | 0,00% / — / 1,000× | 85,19% / 172,0 / 1,000× |
| Tăng lên 2 lượt/model, b3-retry/chaos.json | 94,20% / 203,0 / 1,232× | 0,00% / — / 2,000× | 88,89% / 1141,0 / 1,185× |
| Thêm circuit breaker, b4-breaker/chaos.json | 94,20% / 203,0 / 1,232× | 0,00% / — / 0,290× | 86,42% / 1141,0 / 1,136× |
| Thêm fallback, còn retry 429, b5-fallback/chaos.json | 100,00% / 203,0 / 1,290× | 100,00% / 109,0 / 1,290× | 88,89% / 1156,0 / 1,136× |
| Bỏ retry 429, b6-no-quota-retry/chaos.json | 100,00% / 203,0 / 1,290× | 100,00% / 140,0 / 1,319× | 85,19% / 188,0 / 1,074× |
| Policy cuối cùng, chaos.json | 100,00% / 172,0 / 1,290× | 100,00% / 125,0 / 1,319× | 85,19% / 203,0 / 1,074× |

Hai bước đầu còn một lượt/model, nên chưa có lần chờ hay retry thực tế. Từ hai lượt, cap retry giữ tải tăng có giới hạn. Jitter lấy đều từ 0 đến trần backoff mũ, bắt đầu ở 40 ms và giới hạn ở 160 ms, cộng vào sau thời gian provider yêu cầu chờ nếu có. Breaker mở sau 4 lỗi liên tiếp, chờ 1 giây rồi cho một request thử mỗi model. Một kết quả đến muộn từ trước khi breaker mở không đổi trạng thái của lượt thử. Với outage, fallback chiếm 100,00% số response thành công ở policy cuối. Model nhỏ hơn cần SLI chất lượng riêng nếu đưa vào production. Gateway frozen gọi hook admission của breaker một lần cho mỗi model, nên request thử đã qua có thể gọi thêm một lượt theo giới hạn retry, và hook ghi kết quả chỉ nhận đúng/sai nên lỗi 429 cũng góp vào số lỗi của breaker.

**B2.** Retry 502, 503 và 504 vì upstream có thể phục hồi sau lỗi chuyển tiếp, quá tải ngắn hoặc timeout. Giới hạn còn một lần retry trên mỗi model và đặt socket timeout 750 ms để một lần chờ upstream kéo dài ít hơn. Timeout này áp dụng cho thao tác socket, còn tổng thời gian của nhiều lượt có thể vượt mục tiêu TTFT. Với 400 hoặc 401, sửa input hoặc xác thực mới giúp request thành công. Gửi lại y nguyên tiêu tốn thời gian và tải provider. Nếu request thật gây tác dụng phụ, cần idempotency key và dừng retry khi đã stream token cho client.

**B3.** Ở bước còn retry 429, quota cho 88,89% thành công, p95 1156,0 ms và amplification 1,136×. Bỏ retry 429 cho 85,19%, p95 188,0 ms và 1,074×. So sánh dùng **results/b5-fallback/chaos.json** và **results/b6-no-quota-retry/chaos.json**, hai cấu hình chỉ đổi điều kiện retry. Trong provider mock, Retry-After của 429 tối thiểu một giây, đã vượt ngân sách TTFT 800 ms trước khi bắt đầu lượt gọi tiếp theo. Policy cuối trả kết quả quota sớm. Fallback vẫn có thể được thử do luồng cố định của gateway và dùng chung bucket theo key, nên đổi model không tạo thêm quota.

## Phần C — Công bằng giữa tenant và load shedding

**C1.** Sáu slot và thời gian phục vụ ước lượng ở phần D cho khoảng 15,35 request/giây ở tải bão hòa. Refill 9,5 request/giây mỗi tenant để một nguồn tải liên tục còn chừa khoảng 5–6 request/giây cho nguồn khác. Burst 12 cho phép đỉnh ngắn đi qua và cạn dần nếu tenant vượt refill lâu. Bucket tính refill bằng đồng hồ monotonic và khóa toàn bộ thao tác nạp, kiểm và trừ token. Giới hạn 11 in-flight giữ số request chờ gần tối đa 5 khi cả 6 slot chính bận. Gateway frozen đọc rồi tăng in-flight ở hai vùng khóa, vì vậy giới hạn có thể lệch nhẹ khi nhiều request đến cùng lúc.

**C2.** HTTP 503 sớm giải phóng tài nguyên và tránh đưa thêm request vào hàng chờ, giúp request đã nhận có cơ hội lấy token đầu đúng hạn. Bucket trả 429 cho tenant vượt phần tải của mình. Các lượt đo nằm trong **results/before/fairness.json**, **results/c1-bucket/fairness.json** và **results/fairness.json**. Lượt trung gian dùng refill 9, burst 9 và chưa bật shedding. Lượt cuối điều chỉnh burst/refill và bật giới hạn in-flight. Log cuối ghi 8 request bị shed, với thời gian phản hồi trung vị 0,0 ms tính từ total_ms. **results/fairness.requests.jsonl**

| Lượt đo | Tenant | Request | Good rate | p95 TTFT (ms) | Mã HTTP × số lượng |
|---|---|---:|---:|---:|---|
| Starter | shop | 36 | 11,11% | 9984,0 | 200 × 36 |
| Starter | noisy | 305 | 5,57% | 9922,0 | 200 × 265, 504 × 12, 429 × 28 |
| Chỉ thêm bucket | shop | 36 | 100,00% | 625,0 | 200 × 36 |
| Chỉ thêm bucket | noisy | 305 | 32,13% | 625,0 | 200 × 98, 429 × 207 |
| Policy cuối | shop | 36 | 97,22% | 313,0 | 200 × 35, 503 × 1 |
| Policy cuối | noisy | 305 | 32,46% | 375,0 | 200 × 99, 503 × 7, 429 × 199 |

**C3.** Với ba replica dùng bộ nhớ riêng, tenant phân phối đều có thể nhận gấp ba refill và gấp ba burst đã cấu hình. Production dùng một bucket Redis theo tenant, chạy Lua nguyên tử để lấy thời gian, tính refill, kiểm và trừ chi phí trong một thao tác. Ước lượng token input, giữ chỗ theo giới hạn output, quyết toán theo token thực tế khi stream kết thúc và ghi quota theo provider/model áp dụng.

## Phần D — Capacity, đầu gối và định luật Little

**D1.** Harness lấy bậc đầu tiên có good rate dưới 99% làm dấu hiệu vi phạm SLO. Starter chạm ngưỡng ở 16 req/s và có đỉnh goodput 16,50 req/s. Policy cuối chạm ngưỡng sớm hơn ở 12 req/s vì request bị từ chối cũng làm giảm good rate, và có đỉnh 16,33 req/s. Ở 28 req/s, p95 TTFT giảm từ 5282,0 xuống 468,0 ms. Policy cuối giữ 16,33 req/s tốt, bằng 100,00% đỉnh đo được. Dữ liệu từ **results/before/ramp.csv**, **results/ramp.csv** và hai tệp **ramp_meta.json** tương ứng.

| Offered (req/s) | Goodput trước | Goodput sau | Good rate trước | Good rate sau |
|---:|---:|---:|---:|---:|
| 4 | 3,50 | 3,50 | 100,00% | 100,00% |
| 8 | 6,33 | 6,33 | 100,00% | 100,00% |
| 12 | 11,83 | 11,67 | 100,00% | 98,59% |
| 16 | 16,50 | 16,33 | 94,29% | 93,33% |
| 20 | 6,67 | 16,00 | 34,48% | 82,76% |
| 24 | 6,83 | 16,17 | 28,28% | 66,90% |
| 28 | 3,00 | 16,33 | 10,17% | 55,37% |

**D2.** Xấp xỉ thời gian giữ slot của request lab dài 32 token bằng TTFT p50 125,0 ms ở bậc tải 4 req/s cộng 31 × TPOT p50 8,58 ms/token. Kết quả 0,391 giây. Theo L = λW, 6 slot cho λ xấp xỉ **15,35 req/s** khi bận liên tục. Đây là ước lượng từ các trung vị ở tải thấp. Goodput quan sát 16,33 req/s khác do mẫu Poisson hữu hạn, mức sử dụng slot và quy ước đếm request hoàn thành sau khi kết thúc 6 giây gửi tải. **results/before/ramp.csv**, **results/before/baseline.json**, **results/ramp_meta.json**

**D3.** Bậc 8 req/s là bậc cao nhất còn đạt good rate 99%, với lưu lượng hoàn thành thực đo là 6,33 req/s. Lấy con số này làm năng lực an toàn của một cặp gateway–provider, cần ⌈60 ÷ 6,33⌉ = **10 provider và 10 gateway** theo bố trí một-một, trung bình 6,00 req/s mỗi cặp. Giả định bộ cân bằng tải phân phối đều, mỗi provider có sáu slot độc lập, bucket tenant được chia sẻ, quota upstream đủ và độ dài đầu ra tương tự lab. Cần đo lại ở trạng thái ổn định với phân bố tải và độ dài token thực tế. **results/ramp.csv**

## Phần E — Burn rate, runbook và postmortem

**E1.** Burn rate là tỷ lệ request lỗi chia 1% budget. Ở lưu lượng đều, phần budget 30 ngày tiêu tại ngưỡng bằng burn rate × thời gian cửa sổ dài ÷ 43.200 phút. Hai cửa sổ của mỗi luật cùng phải vượt ngưỡng để phát tín hiệu.

| Luật | Dài / ngắn | Burn | % budget trong cửa sổ dài |
|---|---|---:|---:|
| page-fast | 60 phút / 5 phút | 14,4× | 2% |
| page-slow | 360 phút / 30 phút | 6× | 5% |
| ticket-chronic | 4.320 phút / 360 phút | 1× | 10% |

Fast burn được page sau 34 phút, slow burn sau 273 phút, chronic tạo ticket sau 2200 phút và không page. Blip không page. Số page ngoài các khoảng sự cố giảm từ 5 ở starter xuống 0. Cửa sổ dài tích lũy đủ tác động, cửa sổ ngắn xác nhận sự cố còn diễn ra. Replay tính tác động theo tổng request toàn tháng nên kết quả một sự cố phụ thuộc thời điểm ngày/đêm. **results/before/alerts.json**, **results/alerts.json**

**E2. Runbook page-fast**

1. Nhận page và ghi giờ bắt đầu. Kiểm tra burn 5 và 60 phút, lưu lượng và mẫu số, HTTP 429/503/504, TTFT p95, goodput và fallback share theo model, vùng và tenant.
2. Lọc request log theo status, reason, tenant, model, fallback và attempts. So sánh lý do shed, tenant_rate_limit, breaker_open và provider_*. Nối correlation_id sang trace để xem TTFT, TPOT, số token, độ dài request và mẫu trước/sau thay đổi.
3. Nếu lỗi dồn ở main-large, mở tuyến fallback đã được kiểm thử và giới hạn retry. Kiểm tra success rate, TTFT và đủ quota trước khi tăng tỷ lệ fallback. Nếu lỗi dồn ở một tenant, siết quota của tenant đó trước. Nếu tất cả model cùng quá tải, hạ admission và tạm hoãn tác vụ batch để bảo vệ tải tương tác.
4. Escalate cho đội provider nếu 5xx hoặc timeout tiếp tục qua một cửa sổ 5 phút sau giảm thiểu. Báo incident commander khi nhiều tenant bị ảnh hưởng, fallback hết quota hoặc burn tăng tiếp. Ghi từng thay đổi và số liệu xác nhận.
5. Khi burn ngắn xuống dưới ngưỡng và TTFT p95 ≤ 800 ms, tăng dần tỷ trọng model chính qua probe và canary. Đóng sau khi cả hai cửa sổ đã ổn định, success rate ≥ 99% và fallback share trở về mức bình thường. Tạo ticket theo dõi lượng budget đã dùng.

**E3. Postmortem fast_burn**

- **Tóm tắt và tác động.** Replay có 60 phút lỗi với tỷ lệ lỗi mô phỏng 25,00%, tiêu 4,66% budget tháng sau khi trừ mức nền. Replay gộp mọi request và không định danh tenant, nên chưa thể xác định tenant bị ảnh hưởng nhiều nhất. **results/alerts.json**
- **Timeline theo phút replay.** Mốc 7800 bắt đầu tiêm lỗi. Mốc 7834 page được phát, trễ 34 phút. Mốc 7860 kết thúc tiêm lỗi.
- **Giả thuyết nguyên nhân.** Model chính có thể bị giảm decode capacity trong lúc tải cao, 503 tăng và retry góp thêm tải. Đây là giả thuyết vận hành. Replay chỉ tiêm tỷ lệ lỗi, cần đối chiếu saturation, provider_calls, tỷ trọng fallback và lịch thay đổi để xác minh.
- **Điều làm tốt và cần cải thiện.** Hai cửa sổ bắt được sự cố nhanh và tránh đánh thức on-call vì blip. Thời gian chờ đủ tín hiệu khiến người trực cần dashboard theo model để nhận ra sớm và phân loại lỗi provider, quota hay admission.
- **Việc tiếp theo.** SRE sở hữu dashboard burn/TTFT và phân nhóm 429/503/504 theo tenant/model trước buổi diễn tập tới. Đội gateway kiểm thử failover và giới hạn retry bằng hai ca chaos trước lần phát hành tiếp. Đội provider bổ sung cảnh báo số slot bận và p95 thời gian xếp hàng trước lần chạy tải 60 req/s.

## Ghi chú dùng AI

OpenAI Codex đã đọc đề, triển khai policy và cảnh báo, chạy phép đo trên máy nêu ở đầu báo cáo, rồi soạn báo cáo từ kết quả. Codex tính lại p95 từ log từng request, đối chiếu các ngưỡng rubric với tệp sinh bởi harness và chạy labkit để kiểm tra fingerprint cùng hình thức bài nộp.
