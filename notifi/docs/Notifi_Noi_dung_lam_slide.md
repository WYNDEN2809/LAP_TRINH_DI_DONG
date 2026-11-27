# Notifi nội dung thuyết trình hệ thống thông báo bất đồng bộ

**Đề tài:** Thiết kế hệ thống gửi thông báo bất đồng bộ bằng hàng đợi và cơ chế thử lại, minh họa bằng ứng dụng Android Notifi.

**Ngày đối chiếu mã nguồn:** 23/11/2026.

Notifi minh họa cách tách việc tiếp nhận yêu cầu khỏi việc gửi push, thử lại có giới hạn khi gặp lỗi và lưu lịch sử để giải thích từng kết quả. Bài trình bày lấy queue, worker và retry làm trọng tâm; các chức năng mở rộng của project được trình bày sau luồng cốt lõi.

Tài liệu gồm nội dung đưa lên slide, lời dẫn và hình minh họa đề xuất. Có thể dùng 14 slide chính trong khoảng 18–22 phút, gồm 5–6 phút demo. Hai slide bổ sung dành cho phần mở rộng hoặc trả lời câu hỏi. Thời lượng này là gợi ý tổ chức bài nói.

## 1 Quy ước phạm vi để trình bày đúng phiên bản

Bản mô tả 3.1 trong file người dùng cung cấp là phạm vi demo ban đầu. Mã nguồn hiện tại đã có thêm chức năng. Khi nói “hệ thống hiện tại”, dùng cột cuối dưới đây; không trình bày toàn bộ yêu cầu ban đầu như trạng thái hiện có.

| Nội dung | Demo ban đầu trong mô tả 3.1 | Mã nguồn hiện tại |
|---|---|---|
| Lưu dữ liệu | SQLite | Docker Compose chọn PostgreSQL 16; vẫn có SQLite dự phòng và phục vụ kiểm thử |
| Hàng đợi | Một queue | `high`, `default`, `bulk`; worker còn nghe queue cũ `notifi` |
| Retry | Hai lần thử lại sau 5 và 10 giây | Mặc định tối đa ba attempt, backoff tăng dần, bật jitter |
| Rate limit | Dừng và ghi `RATE_LIMITED` | Có nhánh lập lịch lại; còn giới hạn xử lý `Retry-After` cần hoàn thiện |
| Người nhận | Một thiết bị demo | Gửi đơn; campaign theo danh sách thiết bị, thiết bị hoạt động hoặc topic |
| Theo dõi | Trạng thái gửi và attempt | Thêm sự kiện do Android báo về |
| Phục hồi | Kiểm tra thủ công | Có sweeper cho một số trạng thái bị kẹt |
| Chống trùng yêu cầu | Chưa có | API hỗ trợ `Idempotency-Key` tùy chọn |
| Xác thực | Chưa có | Có `X-API-Key` cho API tạo thông báo/campaign; Compose đang đặt `AUTH_MODE=off` |

**Liên hệ sách:** Chapter 10, *Design a Notification System*, là định hướng cho bài toán notification. Chỉ sử dụng các ý phù hợp với project: tách thành phần, hàng đợi, worker, retry và quan sát kết quả. Các tên trạng thái, thư viện và thông số demo là lựa chọn của Notifi, không phải cấu hình được trích từ sách. Không cần đưa thiết kế email, SMS hoặc quy mô hàng triệu người dùng vào phần chính.

## 2 Nội dung các slide chính

### Slide 1 Đề tài và mục tiêu

**Đưa lên slide**

- Notifi — hệ thống gửi thông báo bất đồng bộ.
- Tiếp nhận yêu cầu nhanh, xử lý gửi ở nền.
- Thử lại khi lỗi tạm thời và dừng khi hết số lần cho phép.
- Theo dõi từ yêu cầu gửi đến sự kiện trên Android.

**Lời dẫn:** “Ví dụ, hệ thống học tập cần thông báo có bài tập mới. Project này tập trung vào cách tiếp nhận, xếp hàng, gửi và giải thích kết quả khi quá trình gửi gặp lỗi.”

**Hình đề xuất:** Ảnh trang điều khiển bên cạnh điện thoại có thông báo thật. Chỉ dùng ảnh chụp thực tế của demo.

### Slide 2 Vấn đề khi gửi thông báo ngay trong API

**Đưa lên slide**

- API phải đợi dịch vụ push phản hồi.
- Dịch vụ ngoài chậm hoặc lỗi làm kéo dài thời gian xử lý request.
- Nhiều yêu cầu cùng lúc cần nơi chờ xử lý.
- Cần biết yêu cầu nào đang chờ, đã thử bao nhiêu lần và vì sao thất bại.

**Lời dẫn:** “Nếu API gọi FCM trực tiếp, thời gian trả lời phụ thuộc vào việc gửi. Notifi lưu yêu cầu rồi đưa vào queue để worker xử lý sau. API vẫn phải chờ thao tác DB và enqueue, nhưng không phải chờ kết quả gửi push.”

**Hình đề xuất:** Hai dòng so sánh `Web → API → FCM → phản hồi` và `Web → API → DB + queue → HTTP 202`.

### Slide 3 Phạm vi thực hiện

**Đưa lên slide**

- Web tạo thông báo và theo dõi tiến trình.
- Backend lưu công việc, đưa vào queue và cung cấp API tra cứu.
- Worker gửi qua Firebase Cloud Messaging.
- Android nhận push, hiển thị và mở chi tiết.
- Bốn demo: gửi bình thường, worker dừng, lỗi tạm thời, lỗi liên tục.

**Lời dẫn:** “Phần chính chỉ cần một laptop và một điện thoại để chứng minh cơ chế. Project hiện có thêm campaign và tracking, nhưng không cần dùng các phần đó để giải thích queue và retry.”

**Hình đề xuất:** Bốn ô Web, Backend, Worker, Android.

### Slide 4 Kiến trúc tổng thể

**Đưa lên slide**

- Luồng gửi: Web → FastAPI → Redis/RQ → Worker → FCM → Android.
- PostgreSQL lưu thiết bị, thông báo, attempt và sự kiện.
- Web và Android đọc lịch sử qua API.
- Android gửi sự kiện về API qua WorkManager.

```mermaid
flowchart LR
    W[Web điều khiển] --> A[FastAPI]
    A --> Q[Redis và RQ]
    Q --> K[Worker]
    K --> F[FCM]
    F --> M[Android]
    A <--> D[(PostgreSQL)]
    K <--> D
    M -->|Đọc lịch sử và gửi sự kiện| A
    S[Sweeper] --> D
    S --> Q
```

**Lời dẫn:** “Redis giữ công việc cần thực thi. Database giữ trạng thái nghiệp vụ và lịch sử. FCM chuyển push đến thiết bị; app đọc danh sách thông báo từ API bằng một luồng riêng.”

**Gợi ý trình bày:** Tô nổi luồng gửi chính; làm nhạt đường đọc lịch sử và sweeper để sơ đồ dễ theo dõi.

### Slide 5 Công nghệ và vai trò

**Đưa lên slide**

| Thành phần | Công nghệ | Vai trò |
|---|---|---|
| Android | Kotlin, Compose, Material 3 | Giao diện và hiển thị thông báo |
| Kết nối app | Retrofit, Firebase Messaging, WorkManager | Gọi API, nhận push, gửi sự kiện nền |
| API | Python, FastAPI, Pydantic | Kiểm tra dữ liệu, tiếp nhận và tra cứu |
| Dữ liệu | PostgreSQL, psycopg | Lưu trạng thái và lịch sử |
| Xử lý nền | Redis, RQ | Hàng đợi, worker, lịch retry |
| Push | Firebase Admin SDK và FCM | Backend gửi push tới Android |
| Triển khai | Docker Compose | Chạy các thành phần trên máy demo |

**Lời dẫn:** “Mỗi công nghệ đảm nhận một vai trò cụ thể. FastAPI không tự biến request thành công việc bền vững; Redis/RQ đảm nhận phần queue. Firebase không thay thế database lịch sử của project.”

### Slide 6 Một thông báo đi qua hệ thống như thế nào

**Đưa lên slide**

1. App đăng ký `installation_id` và FCM token, nhận `device_id`.
2. Web gửi nội dung cùng `device_id` tới API.
3. API lưu thông báo, enqueue ID, trả HTTP 202.
4. Worker nhận ID, bắt đầu attempt và gọi FCM.
5. Worker lưu kết quả; Android xử lý push nếu nhận được.
6. Web/app tải lại trạng thái và timeline.

**Lời dẫn:** “HTTP 202 nghĩa là đã tiếp nhận để xử lý. `ACCEPTED_BY_FCM` nghĩa là FCM chấp nhận yêu cầu gửi. Hai mốc này đều chưa tự chứng minh rằng người dùng đã nhìn thấy thông báo.”

**Hình đề xuất:** Sơ đồ tuần tự sáu bước; đánh dấu HTTP 202 xảy ra trước khi có kết quả FCM trong luồng thông thường.

### Slide 7 Queue và worker giúp gì

**Đưa lên slide**

- Queue giữ công việc đang chờ khi worker tạm dừng và Redis còn hoạt động.
- Worker chạy độc lập với API.
- Có thể tăng số worker để xử lý đồng thời.
- Hệ thống hiện có ba mức ưu tiên `high`, `default`, `bulk`.
- Queue không tự bảo đảm không mất dữ liệu hoặc gửi đúng một lần.

**Lời dẫn:** “Trong demo, dừng worker rồi tạo năm yêu cầu. API vẫn tiếp nhận vì Redis còn chạy. Khi worker hoạt động lại, các yêu cầu chờ mới được xử lý. Đây là bằng chứng trực tiếp cho việc tách tiếp nhận và thực thi.”

**Hình đề xuất:** Năm thẻ công việc trong queue; bật lại worker để các thẻ chuyển sang xử lý.

### Slide 8 Retry có giới hạn

**Đưa lên slide**

- Một attempt là một lần worker thực sự bắt đầu xử lý.
- Mặc định tối đa ba attempt, gồm lần đầu và hai lần thử lại.
- Lỗi tạm thời: ghi lịch sử rồi chờ lần tiếp theo.
- Lỗi vĩnh viễn: dừng; token hết hiệu lực có thể bị vô hiệu hóa.
- Bản hiện tại dùng backoff và jitter; 5 và 10 giây là mốc cơ sở khi tắt jitter.

**Lời dẫn:** “Retry có ích khi sự cố có khả năng tự hết. Sai token hoặc sai cấu hình thường không thể khắc phục chỉ bằng gửi lại. Lỗi quota có chính sách riêng, không nên coi mọi lỗi đều có cùng lịch retry.”

**Hình đề xuất:** `Lần 1 lỗi → chờ → lần 2 lỗi → chờ → lần 3 FCM chấp nhận hoặc FAILED`.

**Ghi chú người trình bày:** Compose bật `RETRY_JITTER=on`. Nếu muốn minh họa đúng hai mốc cơ sở 5/10 giây, cần đồng bộ `RETRY_JITTER=off` ở API, worker và sweeper rồi tạo job mới. Scheduler và thời gian xử lý vẫn có thể làm lần thử bắt đầu muộn hơn. RQ yêu cầu scheduler khi dùng retry theo khoảng chờ: [RQ Exceptions and Retries](https://python-rq.org/docs/exceptions/).

### Slide 9 Trạng thái và lịch sử lần thử

**Đưa lên slide**

```mermaid
flowchart LR
    C[CREATED] --> Q[QUEUED]
    Q --> P[PROCESSING]
    P --> A[ACCEPTED_BY_FCM]
    P --> R[RETRY_WAIT]
    R --> P
    P --> F[FAILED]
    C --> U[UNKNOWN]
```

- `notifications`: kết quả hiện tại của một công việc.
- `attempts`: diễn biến của từng lần thực hiện.
- `UNKNOWN`: chưa xác định được kết quả enqueue.
- Trạng thái nghiệp vụ đọc từ DB, không suy trực tiếp từ trạng thái job RQ.

**Lời dẫn:** “Một task có thể kết thúc bình thường trong RQ sau khi worker ghi lỗi vĩnh viễn vào DB. Vì vậy, nhìn RQ finished không đủ để kết luận thông báo thành công.”

**Ghi chú hình:** Đây là sơ đồ luồng chính; các nhánh lỗi enqueue, worker nhận sớm và phục hồi nằm trong tài liệu cơ chế.

### Slide 10 Phân biệt gửi thành công và người dùng nhận

**Đưa lên slide**

| Mốc | Ý nghĩa trong Notifi |
|---|---|
| HTTP 202 | API đã tiếp nhận yêu cầu |
| `ACCEPTED_BY_FCM` | FCM đã chấp nhận yêu cầu gửi |
| `DELIVERED` | App chạy callback nhận thông điệp |
| `DISPLAYED` | App đã gọi hiển thị thông báo sau kiểm tra quyền |
| `DISPLAY_BLOCKED` | App phát hiện quyền hoặc channel không cho hiển thị |
| `OPENED` | App ghi nhận thao tác mở gắn với thông báo |

**Lời dẫn:** “Project có thêm tracking để phân biệt các mốc này. Tuy nhiên `DISPLAYED` vẫn không chứng minh mắt người dùng đã nhìn thấy, và `OPENED` không chứng minh họ đã đọc hết nội dung. Sự kiện có thể về backend chậm do mạng hoặc lịch chạy nền.”

**Hình đề xuất:** Hai timeline song song: gửi ở server và sự kiện ở thiết bị. Có thêm `DISMISSED` khi người dùng gạt thông báo.

### Slide 11 Demo gửi bình thường và hàng đợi

**Đưa lên slide**

| Demo | Thao tác | Bằng chứng cần chỉ ra |
|---|---|---|
| D01 | Gửi một thông báo `NORMAL` | Một attempt được FCM chấp nhận và push thật trên điện thoại |
| D02 | Dừng worker khi đã rảnh, tạo năm thông báo, bật lại | Năm job chờ; API vẫn nhận; sau đó worker xử lý |

**Lời dẫn D01:** “Tôi đối chiếu cùng một job ID trên web và app. Trạng thái FCM và thông báo trên điện thoại là hai bằng chứng ở hai phía khác nhau.”

**Lời dẫn D02:** “Tôi chỉ dừng worker, giữ API, Redis và database hoạt động. Năm job này là năm thông báo đến cùng một điện thoại, không phải năm thiết bị.”

**Chuẩn bị:** Hoàn tất các job đang chạy trước khi dừng. Nếu đã scale nhiều worker, dừng toàn bộ worker phục vụ các queue demo.

### Slide 12 Demo lỗi tạm thời và lỗi liên tục

**Đưa lên slide**

| Demo | Chế độ | Kết quả mong đợi với tối đa ba attempt |
|---|---|---|
| D03 | `FAIL_FIRST_TWO` | Hai lỗi `MOCK`, lần ba gọi FCM thật |
| D04 | `ALWAYS_FAIL` | Ba lỗi `MOCK`, cuối cùng `FAILED` và `RETRIES_EXHAUSTED` |

**Lời dẫn:** “Đây là lỗi giả lập có chủ đích trước khi gọi FCM, giúp quan sát retry ổn định. Trong D03, lần ba vẫn phụ thuộc vào FCM thật. Trong D04, không lần nào gửi tới FCM.”

**Hình đề xuất:** Chụp timeline đủ ba attempt, làm rõ `MOCK` và `FCM`.

**Ghi chú:** Giữ `RETRY_MAX_ATTEMPTS=3`. Mã hiện tại của `FAIL_FIRST_TWO` gây lỗi đến trước attempt cuối theo cấu hình; thay đổi số attempt có thể khiến tên chế độ không còn đúng nghĩa “hai lần đầu”.

### Slide 13 Các phần mở rộng hiện có

**Đưa lên slide**

- Campaign: gửi tới danh sách thiết bị, nhóm hoạt động hoặc topic.
- Batch theo thiết bị: chia lô tối đa 500 message, lưu kết quả từng người nhận.
- API hỗ trợ idempotency key và nhận diện dịch vụ gửi.
- Sweeper đối soát một số job bị kẹt và dọn dữ liệu cũ.
- Android lưu hàng đợi sự kiện cục bộ rồi gửi về backend.

**Lời dẫn:** “Các phần này mở rộng từ bài toán gửi đơn. Chúng giúp quản lý nhiều yêu cầu và quan sát kết quả tốt hơn. Có mã hỗ trợ 1.000 mục tiêu không đồng nghĩa đã chứng minh 1.000 điện thoại nhận push trong một thời gian cam kết.”

**Ghi chú:** `DONE` của campaign theo thiết bị nghĩa là kết thúc vòng phân phối ban đầu; notification con có thể còn retry. Topic không có lịch sử từng thiết bị như nhánh gửi trực tiếp.

### Slide 14 Kết quả và giới hạn

**Đưa lên slide**

- Tách tiếp nhận yêu cầu khỏi gửi push bằng queue và worker.
- Có retry hữu hạn, trạng thái và timeline để giải thích kết quả.
- Không bảo đảm gửi đúng một lần; timeout có thể dẫn đến push trùng.
- DB và Redis chưa có transaction chung; phục hồi chưa bao phủ mọi sự cố.
- Cấu hình demo đang tắt xác thực; chưa phải hệ thống production hoàn chỉnh.

**Lời dẫn:** “Giá trị chính của project là làm rõ cơ chế bất đồng bộ và cách xử lý lỗi có thể quan sát. Để vận hành thực tế, cần tiếp tục hoàn thiện độ tin cậy, bảo mật và kiểm thử tải trên hạ tầng thật.”

**Kết bài:** “Từ một lần bấm gửi, Notifi cho thấy công việc được tiếp nhận, xếp hàng, thử gửi, thử lại và ghi nhận kết quả như thế nào.”

## 3 Hai slide bổ sung

### Slide bổ sung 1 Chống trùng ở ba vị trí

| Vị trí | Cơ chế hiện có | Giới hạn |
|---|---|---|
| API tạo yêu cầu | `Idempotency-Key` cùng payload trả lại resource cũ trong TTL | Chỉ có tác dụng khi client gửi và dùng lại đúng key |
| Worker | Cập nhật trạng thái có điều kiện và kiểm tra số attempt | Không tạo transaction chung với FCM |
| Android | Cùng job ID dùng cùng tag và notification ID | Chủ yếu thay thế thông báo đang hiển thị; không bảo đảm người dùng chỉ bị báo một lần |

**Lời dẫn:** “Ba cơ chế giải quyết ba nguồn trùng khác nhau. Chống tạo trùng trong API không tự loại bỏ trùng khi FCM đã nhận nhưng worker mất phản hồi.”

### Slide bổ sung 2 Hướng hoàn thiện

- Transactional outbox để thu hẹp khoảng hở giữa ghi DB và enqueue.
- Tôn trọng đầy đủ `Retry-After`, tránh thử lại sớm khi bị quota.
- Tách worker phục vụ ưu tiên cao và batch; đo độ trễ trên queue thật.
- Bảo vệ API đọc, ghi và sự kiện bằng xác thực và phân quyền phù hợp.
- Khóa phiên bản dependency và bổ sung bằng chứng chạy end to end.

**Lời dẫn:** “Đây là hướng tiếp theo, không phải những tính năng tôi khẳng định đã hoàn tất. Không cần thêm email, SMS hoặc nhiều dịch vụ nếu chưa có nhu cầu tương ứng.”

## 4 Kịch bản trình diễn trong khoảng sáu phút

| Thời lượng dự kiến | Nội dung | Điều cần nói |
|---|---|---|
| 30 giây | Giới thiệu web, app và device ID | Cùng một thiết bị demo |
| 45 giây | D01 | HTTP 202, FCM chấp nhận và push thật là các mốc riêng |
| 90 giây | D02 | Dừng worker khi rảnh, tạo năm job, bật lại |
| 60 giây | D03 | Hai lỗi MOCK; attempt thứ ba gọi FCM |
| 60 giây | D04 | Dừng ở ba attempt, không retry vô hạn |
| 45 giây | Mở chi tiết và nhắc giới hạn | Timeline giải thích kết quả; không cam kết exactly once |

Thời lượng thực tế phụ thuộc scheduler, mạng và FCM. Trong lúc chờ D03/D04, giải thích attempt và trạng thái `RETRY_WAIT`; không bấm gửi liên tục để “thúc” retry.

**Trước buổi trình bày**

- Điện thoại có Internet, quyền thông báo và channel được bật.
- Điện thoại truy cập được backend; device ID trên web khớp app.
- D01 gọi FCM thật thành công trước khi bắt đầu bốn demo.
- Cấu hình tối đa ba attempt; xác định rõ có bật jitter hay không.
- Chọn chế độ cụ thể, không dùng `RANDOM` cho D01–D04.
- Chuẩn bị ảnh/video chạy thử dự phòng; nếu dùng video thì nói rõ là bản quay trước.
- Không đưa token hoặc credential vào ảnh chụp slide.

## 5 Câu hỏi thường gặp khi bảo vệ

**Vì sao cần Redis nếu đã có database?** Database lưu nội dung và kết quả để tra cứu. Redis/RQ cung cấp queue, phân phối công việc cho worker và lịch retry. Hai thành phần giải quyết hai nhu cầu khác nhau.

**Tắt app thì còn nhận được thông báo không?** Data message đi qua Firebase Messaging Service khi được hệ điều hành phân phối. Khả năng nhận phụ thuộc trạng thái app, thiết bị, mạng và chính sách Android; không khẳng định luôn nhận trong mọi trường hợp, đặc biệt khi bị force stop. Xem [tài liệu nhận FCM trên Android](https://firebase.google.com/docs/cloud-messaging/android/receive-messages).

**FCM chấp nhận rồi sao điện thoại chưa thấy?** Có thể đang chờ phân phối, thiết bị mất mạng hoặc quyền hiển thị bị tắt. Đối chiếu sự kiện từ app; lịch sử thông báo tải qua API không phải bằng chứng push đã tới máy.

**Retry có gửi trùng không?** Có thể. Ví dụ FCM đã nhận nhưng phản hồi bị timeout. Worker retry vì không biết kết quả lần trước; tag theo job ID chỉ giảm trùng hiển thị.

**Tại sao không retry mọi lỗi?** Lỗi tạm thời có khả năng hết; token sai, credential sai hoặc tham số sai thường cần sửa dữ liệu/cấu hình. Quota còn yêu cầu chờ theo dịch vụ. Xem [mã lỗi FCM](https://firebase.google.com/docs/cloud-messaging/error-codes).

**Đã hỗ trợ 1.000 người dùng thật chưa?** Có đường xử lý campaign với giới hạn mục tiêu mặc định 1.000 và script kiểm thử mô phỏng. Script giả lập gửi FCM và bỏ qua enqueue thật; không dùng kết quả của nó để tuyên bố hiệu năng end to end trên 1.000 thiết bị thật.

**Thêm worker có giải quyết mọi vấn đề không?** Không. Còn giới hạn database, FCM, kết nối mạng, chia tải ưu tiên và khoảng hở giữa các thành phần.

**Nội dung nào lấy từ sách?** Chương sách định hướng bài toán notification và cách nhìn hệ thống. Nội dung trình bày cụ thể ở đây là cách Notifi hiện thực phần queue, worker, retry và theo dõi; không sao chép toàn bộ kiến trúc của chương.

## 6 Tài liệu và mã nguồn để đối chiếu

- Mô tả gốc do người dùng cung cấp: [Notifi_Mo_ta_yeu_cau.md](<C:/Users/NGUYEN HOANG KHANG/Downloads/Notifi_Mo_ta_yeu_cau.md>), bản 3.1 ngày 15/11/2026.
- Kiến trúc triển khai: [docker-compose.yml](D:/Android/android_studio_project/notifi/docker-compose.yml).
- Worker: [worker.py](D:/Android/android_studio_project/notifi/server/app/worker.py).
- Retry và queue: [scheduler.py](D:/Android/android_studio_project/notifi/server/app/queue/scheduler.py).
- Mô hình và trạng thái: [models.py](D:/Android/android_studio_project/notifi/server/app/models.py), [state.py](D:/Android/android_studio_project/notifi/server/app/state.py).
- Tài liệu giải thích chi tiết đi kèm: [Notifi_He_thong_va_co_che.md](D:/Android/android_studio_project/notifi/docs/Notifi_He_thong_va_co_che.md).
- Alex Xu, *System Design Interview — An Insider’s Guide*, Chapter 10, *Design a Notification System*. [Trang chương trên ByteByteGo](https://bytebytego.com/courses/system-design-interview/design-a-notification-system) yêu cầu đăng nhập tại thời điểm tra cứu; tài liệu này không trích nguyên văn hay khẳng định đã đối chiếu toàn văn chương.

**Phạm vi bằng chứng:** Nội dung “hiện tại” được đối chiếu từ mã nguồn và cấu hình. D01–D04 ở trên là kịch bản cùng kết quả mong đợi, không phải biên bản xác nhận đã chạy thành công trong lần soạn tài liệu này.
