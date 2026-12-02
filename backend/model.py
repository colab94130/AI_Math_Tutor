import os
os.environ["HF_HOME"] = "/home/nic0/HF_Models"

import asyncio
import torch
import io
from PIL import Image
from transformers import Qwen2_5_VLForConditionalGeneration, AutoProcessor, TextIteratorStreamer, BitsAndBytesConfig
from threading import Thread
from peft import PeftModel

model = None
processor = None
device = "cuda" if torch.cuda.is_available() else "cpu"

MATH_CHEAT_SHEET = """
【分類原則】：請先觀察題目「最核心的運算符號與結構」，再對照下方單元特徵進行分類。

01 乘法公式：
【概念特徵】(a±b)²、a²-b²、和的平方、差的平方、平方差、巧算純數字平方或乘積、面積分割。
【經典題型】
- 純數字巧算：199²、99×101、18×97、1993.5²。
- 套用特定公式展開或求值：(-x+y)²、已知 a+b=5, ab=6 求 a²+b²。

02 多項式加減：
【概念特徵】單項式、常數項、同類項合併、降冪排列、升冪排列、去括號（小括號/中括號）、直式加減法、項數、係數。
【經典題型】
- 橫式去括號加減化簡：(x² - 1) - [2x² - x - 4 + (2x² - 1)]、(3x² - 2x + 1) - (x² + 5x)。
- 直式加減法：上下對齊次方進行多項式相加或相減。
- 求兩個多項式的和或差、求圖形周長。
【特別注意】：
- 括號前面只有「正號 +」或「負號 -」（例如 -(2x²-x) 只是去括號變號），這屬於「02 多項式加減」，不是乘法！
- 單純的係數與未知數（例如 5x²、-3x）屬於多項式的項，不是乘法！

03 多項式乘除：
【概念特徵】明確的乘號（×、·）、括號相乘展開、單項式乘多項式、除號（÷）、長除法、分離係數法、商式、餘式。
【經典題型】
- 明確出現「多項式相乘」：(-6x) × (-5x+8)、(2x+1)(3x-4)、數字或未知數緊貼括號相乘如 3(x²-2x) - 2(x+1)。
- 明確出現「除法、商式、餘式」：(6x² - 7x - 3) ÷ (2x - 3)。
【判定條件】：必須「明確看到」兩個括號相乘、數字/未知數乘以括號、乘號（×/·）、除號（÷）、或「商式/餘式」字樣，才能選 03！若只有括號加減與變號，請選 02。

04 平方根意義：
【概念特徵】√、正平方根、負平方根、完全平方數、十分逼近法、估算、比較根號大小。
【經典題型】
- 求 144、289 的平方根或正平方根。
- 判斷 √15 或 √200 介於哪兩個連續整數之間。
- 比較 √10、3、√11 的大小關係。
【混淆判定】：僅限探討平方根定義、求某數的平方根、估算範圍與比大小。若涉及「化簡為最簡根式、有理化分母、根式四則運算」，一律歸類為「05 根式運算」。

05 根式運算：
【概念特徵】最簡根式、有理化分母、同類根式合併、共軛、根號加減乘除。
【經典題型】
- 化簡為最簡根式：化簡 √540。
- 根式的加減乘除與有理化分母：(-3√5) × 2√10、(√2⁵ + 1)(√2⁵ - 1)。
【混淆判定】：純粹考根號的化簡與四則運算選 05；但若題目背景是「直角三角形、斜邊、兩點距離、幾何圖形邊長」且最後只是順便化簡根號，一律歸類為「06 畢氏定理」。

06 畢氏定理：
【概念特徵】直角三角形、斜邊、兩股、勾股定理、a² + b² = c²、畢氏數、坐標平面兩點距離公式。
【經典題型】
- 已知直角三角形兩股長為 3 和 4，求斜邊長。
- 梯子斜靠牆面滑動問題、幾何圖形求邊長或面積。
- 求坐標平面上兩點 A(x1, y1) 與 B(x2, y2) 的距離。
【混淆判定】：只要題目涉及直角三角形或兩點距離公式，即使計算過程包含大量根式運算或乘法公式，一律最高優先歸類為「06 畢氏定理」。
"""
def load_model():
    global model, processor
    MODEL_ID = "Qwen/Qwen2.5-VL-7B-Instruct"
    LORA_PATH = "./model/qwen-vl-math-tutor-v3-final"

    print("⏳ 1/3 載入處理器 (Processor)...")
    processor = AutoProcessor.from_pretrained(MODEL_ID, max_pixels=768 * 28 * 28)

    print("⏳ 2/3 載入基礎模型 (包含 4-bit 量化)...")
    quant_config = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_compute_dtype=torch.bfloat16)
    base_model = Qwen2_5_VLForConditionalGeneration.from_pretrained(
        MODEL_ID, torch_dtype=torch.bfloat16, quantization_config=quant_config, device_map="auto"
    )

    print(f"🔗 3/3 正在掛載 LoRA 微調權重 ({LORA_PATH})...")
    model = PeftModel.from_pretrained(base_model, LORA_PATH)
    model.eval()
    print("✅ 專屬數學家教模型 (v3) 載入完成！")

async def _generate_text_async(messages, content_list, deterministic=True):
    streamer = _run_streamer(messages, content_list, deterministic=deterministic)
    result = ""
    for chunk in streamer:
        if chunk:
            result += chunk
            await asyncio.sleep(0.001)
    return result.strip()

# =========================================================
# 首頁與共同模組
# =========================================================
async def process_qwen_ocr_only(image_bytes):
    system_content = (
        "你是一個『絕對客觀』、『毫無感情』且『零數學邏輯』的 OCR 像素轉譯器。\n"
        "【最高指導原則】：你現在是一台笨拙的影印機，請照實轉譯圖片中的所有『算式』與『文字』。\n"
        "⚠️ 【嚴禁腦補與糾錯（致命錯誤）】：\n"
        "1. 學生極有可能寫錯公式（例如把 + 寫成 -，把 1 寫成 7）。『絕對禁止』用數學邏輯去判斷上下文！錯的就讓它是錯的！\n"
        "2. 嚴禁自動修正任何符號。就算你看到明顯違反數學常理的算式，也必須一字不漏地照實輸出。\n"
        "3. 請特別注意形近字（如 1、7、l、I）與運算符號（+、-），放大檢視筆畫，絕不可憑直覺輸出。\n"
        "🔍 【視覺符號消歧義（僅限辨識模糊筆畫，非數學糾錯）】：\n"
        "1. 點號判定（小數點 vs. 乘號）：當數字間出現圓點時，請結合點號位置與前後算式上下文，仔細分辨它是「乘號（\\cdot）」還是「小數點（.）」，避免將乘法誤判為小數（例如將 5 \\cdot 500 誤看成 5.500）。\n"
        "2. 分數結構完整性：若前後算式或等號後續步驟呈現分數形式（\\frac{}{}），請務必再次仔細掃描前面對應項目的分數線與分母，確保完整轉譯，切勿漏掉分母而只輸出分子。\n"
        "【格式規定】：所有的數字、未知數與數學算式，請絕對使用單一 $ 符號包裹。\n"
        "⚠️ 【嚴格禁止】：算式內部『絕對禁止』出現中文（如「根號」、「分之」），請一律轉換為標準 LaTeX 語法（例如：\\sqrt{}、\\frac{}{}）。"
    )
    messages = [{"role": "system", "content": system_content}]
    image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    if max(image.size) > 1024: image.thumbnail((1024, 1024))
    content_list = [{"type": "image", "image": image}, {"type": "text", "text": "請精準照實轉譯圖片內容。"}]
    messages.append({"role": "user", "content": content_list})
    return await _generate_text_async(messages, content_list)

def process_explanation(extracted_text):
    system_content = (
        "你是一位台灣數學老師。使用繁體中文（zh-TW）。\n"
        "【任務】：請幫學生解出這題數學題目。\n"
        "【解題原則】：請讓自己一步一步自由思考。先分析題目、列出算式並推導過程，確認無誤後，再於最後給出最終答案。\n"
        "所有的數字、未知數與數學算式，請絕對使用單一 $ 符號包裹。"
    )
    user_prompt = (
        f"請幫我解這題題目：\n"
        f"【題目內容】：\n{extracted_text}\n\n"
        f"請一步一步給出詳細的解題過程："
    )
    messages = [{"role": "system", "content": system_content}]
    content_list = [{"type": "text", "text": user_prompt}]
    messages.append({"role": "user", "content": content_list})
    return _run_streamer(messages, content_list)

# ⚠️ 微型 RAG：單元分類大腦 (包含小抄)
async def process_classification(extracted_text):
    system_content = (
        "你是一個專業的台灣中學數學單元分類器。\n"
        f"【索引小抄（必讀）】：\n{MATH_CHEAT_SHEET}\n\n"
        "請根據題目內容，嚴格比對上述小抄，判斷其屬於哪一個單元。\n"
        "【嚴格輸出規定】：\n"
        "1. 你『只能』從小抄中挑選完全一致的單元名稱。\n"
        "2. 輸出格式必須包含編號與名稱，例如：「01 乘法公式」或「05 根式運算」。\n"
        "3. 絕對不准輸出其他任何廢話、標點符號或解釋！"
    )
    messages = [{"role": "system", "content": system_content}]
    content_list = [{"type": "text", "text": f"題目內容：\n{extracted_text}"}]
    messages.append({"role": "user", "content": content_list})
    return await _generate_text_async(messages, content_list)


# =========================================================
# 智慧考卷專區：雙階段 OCR -> 法官 -> 導師（共 4 次模型呼叫）
# =========================================================

async def process_quiz_ocr(image_bytes, question_text="", standard_solution=""):
    image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    if max(image.size) > 1024:
        image.thumbnail((1024, 1024))

    # 第 1 次模型呼叫：純盲看 OCR（無任何外部提示，物理隔離防腦補）
    blind_system = (
        "你是一個『絕對客觀』且『零數學邏輯』的 OCR 像素轉譯器。\n"
        "【任務】：請完全憑圖片實際筆畫，一字不漏地照實轉譯學生手寫的所有『算式』與『文字』。\n"
        "⚠️ 【嚴禁腦補與糾錯】：\n"
        "1. 學生極有可能寫錯公式或算錯數字，錯的就讓它是錯的，嚴禁自動修正任何符號。\n"
        "2. 請特別注意形近字（1、7、l、I）、運算符號（+、-），以及不要憑空捏造數字 1。\n"
        "3. 多行算式請務必算到底，不可中途結束。\n"
        "【格式規定】：所有數字、未知數與算式請用單一 $ 符號包裹，算式內嚴禁出現中文，一律用標準 LaTeX（如 \\sqrt{}、\\frac{}{}）。"
    )
    blind_content = [{"type": "image", "image": image}, {"type": "text", "text": "請精準照實轉譯圖片中的手寫算式。"}]
    blind_messages = [
        {"role": "system", "content": blind_system},
        {"role": "user", "content": blind_content}
    ]
    blind_ocr = await _generate_text_async(blind_messages, blind_content)

    # 第 2 次模型呼叫：上下文消歧義 ＋ 信心度仲裁
    verify_system = (
        "你是一個具備『雙層信心度仲裁機制』的資深數學 OCR 校對引擎。\n"
        "你會收到：1. 原始圖片、2. 初步盲看辨識稿、3. 原題目與標準詳解。\n"
        "【核心仲裁規則】：\n"
        "1. 請對照『原始圖片』與『初步盲看辨識稿』，並參考『原題目與標準詳解』進行檢查。\n"
        "2. 【低信心筆畫 ➔ 採納上下文消歧義】：若盲看稿與合理算式有差異，且你重新檢 看成小數點 . 或漏掉乘號導致 4 \\cdot 10^2 黏成 410^2、漏看分數線與分母），請善用題目與上下文將其修正為正確的視覺辨識結果。\n"
        "3. 【高信心筆畫 ➔ 強制保留盲看結果】：若你重新檢視圖片後，確認圖片筆畫『清清楚楚就是寫錯』（例如學生真的把 + 寫成 -、算式邏輯錯誤或答案算錯，視覺信心值高），你『必須』以初步盲看稿的真實筆畫為準，照實保留學生的錯誤，絕不可抄寫標準詳解來幫學生作弊！\n"
        "【輸出規定】：\n"
        "1. 請『只輸出』最終仲裁定案後的學生手寫算式，絕對不要輸出比對過程、信心度分析或任何廢話。\n"
        "2. 所有數字、未知數與算式請用單一 $ 符號包裹，算式內嚴禁出現中文，一律使用標準 LaTeX。"
    )
    verify_user_text = (
        f"【原題目】：{question_text}\n"
        f"【標準詳解參考】：{standard_solution}\n"
        f"【初步盲看辨識稿】：\n{blind_ocr}\n\n"
        "請重新檢視圖片並執行信心度仲裁，直接輸出最終確認的學生手寫算式："
    )
    verify_content = [{"type": "image", "image": image}, {"type": "text", "text": verify_user_text}]
    verify_messages = [
        {"role": "system", "content": verify_system},
        {"role": "user", "content": verify_content}
    ]
    final_ocr = await _generate_text_async(verify_messages, verify_content)
    print(f"\n[OCR 階段 1 - 盲看]: {blind_ocr}")
    print(f"[OCR 階段 2 - 仲裁]: {final_ocr}\n")

    return final_ocr

async def process_quiz_judge(question_text, standard_solution, ocr_text, text_answer):
    system_content = (
        "你是一位專業且通情達理的台灣國中數學閱卷官。你的『唯一任務』是判定學生的算式邏輯與最終結論是否正確。\n"
        "【判定基準】：\n"
        "1. 殊途同歸原則：只要學生的推導邏輯合理、結論無誤，即為正確，不需與標準詳解的寫法一模一樣。\n"
        "2. 允許合理簡化比較：若學生利用共同因數直接比較大小（例如寫出 94 × 50 > 90 × 50 進而得出大小關係），即使未將最後數字乘開（如未算出 4700 與 4500），只要邏輯嚴謹且已回答題目所問，仍視為完全正確！\n"
        "3. 認同台灣學生常見數學簡寫：結論只要語意等價即算對（例如：「故乙大」、「乙較大」、「乙 > 甲」完全等同於「乙木板面積大於甲木板面積」；「一樣大」等同於「甲 = 乙」），絕不可因省略主詞或單位而扣分。\n"
        "【強制輸出格式】：\n"
        "1. 若學生完全正確，你『只能』輸出這句話：「這題得到+20分。」\n"
        "2. 若學生有實質計算錯誤、邏輯錯誤或結論相反，你『只能』輸出這句話：「這題得到0分。」\n"
        "⚠️ 絕對禁止輸出任何解釋、步驟或標點符號之外的文字！"
    )
    user_prompt = (
        f"【題目】：{question_text}\n"
        f"【標準詳解參考】：{standard_solution}\n"
        f"【學生文字作答】：{text_answer or '無'}\n"
        f"【學生手寫算式辨識結果】：\n{ocr_text}\n\n"
        "請根據上述資料進行判定："
    )
    messages = [{"role": "system", "content": system_content}]
    content_list = [{"type": "text", "text": user_prompt}]
    messages.append({"role": "user", "content": content_list})
    return await _generate_text_async(messages, content_list)

def process_quiz_explain(question_text, standard_solution, ocr_text, text_answer):
    system_content = (
        "你是一位專業且溫柔的台灣國中數學老師。\n"
        "【任務】：請直接為學生提供這道題目的『完整正確解答流程』。\n"
        "【重要原則】：『不需要』去抓出學生手寫算式錯在哪裡。請直接參考標準詳解，用你溫柔的語氣，一步一步寫出正確的推導步驟與最終答案，讓學生自行對照。\n"
        "【格式規定】：請全程使用繁體中文（zh-TW），所有的數字、未知數與數學算式，請絕對使用單一 $ 符號包裹。\n"
        "⚠️ 【嚴格禁止】：在 $ $ 算式區塊內，『絕對禁止』混用中文描述（如「根號」、「平方」），必須全面使用標準 LaTeX 語法撰寫（例如：\\sqrt{}、\\frac{}{}、x^2）。"
    )
    user_prompt = (
        f"【題目】：{question_text}\n"
        f"【標準詳解參考】：{standard_solution}\n"
        "請直接為學生示範這題完整的正確解題步驟與答案："
    )
    messages = [{"role": "system", "content": system_content}]
    content_list = [{"type": "text", "text": user_prompt}]
    messages.append({"role": "user", "content": content_list})
    return _run_streamer(messages, content_list)

def _run_streamer(messages, content_list, deterministic=True):
    text = processor.apply_chat_template(messages, tokenize=False, add_generation_prompt=True)
    image_list = [img["image"] for img in content_list if img["type"] == "image"]
    if len(image_list) > 0:
        inputs = processor(text=[text], images=image_list, padding=True, return_tensors="pt")
    else:
        inputs = processor(text=[text], padding=True, return_tensors="pt")
    inputs = {k: v.to(device) for k, v in inputs.items()}
    streamer = TextIteratorStreamer(processor.tokenizer, skip_prompt=True, skip_special_tokens=True)
    if deterministic:
        generation_kwargs = dict(
            **inputs,
            streamer=streamer,
            max_new_tokens=1024,
            do_sample=False,
            repetition_penalty=1.05
        )
    else:
        generation_kwargs = dict(
            **inputs,
            streamer=streamer,
            max_new_tokens=1024,
            do_sample=True,
            temperature=0.1,
            top_p=0.9,
            repetition_penalty=1.05
        )
    thread = Thread(target=model.generate, kwargs=generation_kwargs)
    thread.start()
    return streamer