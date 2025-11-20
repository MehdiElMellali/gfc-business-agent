# 🧠 Business Agent (Ollama + LoRA + Tools)

A modular AI agent designed for **compatibility checks, invoice management, and stock control**, powered by **Ollama**, **LoRA fine‑tuning**, and real‑time **API tools**.

---

## 🚀 Features

* **Product Compatibility**: Check if product A works with product B using catalog data.
* **Invoice Handling**: Summaries, validation, extraction, and API creation.
* **Stock Management**: Get stock, update stock, detect low inventory, suggest restocking.
* **Tool-Based Reasoning**: Agent calls your backend APIs instead of hallucinating.
* **LoRA Fine-Tuning**: Inject your custom business logic into model weights.
* **Web App Integration**: Angular, React, .NET, Python… fully compatible.

---

## 📁 Project Structure

```
/business-agent
│
├── Modelfile            # Ollama model + LoRA + system rules
├── lora/                # Fine-tuned LoRA weights
├── backend/             # Python or .NET backend for tools
├── frontend/            # React or Angular client
└── README.md            # This file
```

---

## 🤖 Agent System Rules

```
You are a business assistant specialized in:
- Product compatibility
- Invoicing
- Stock management

You ALWAYS use tools for database actions.
Do not guess. If data is missing, ask.

TOOLS:
- stock.get(item_id)
- stock.update(item_id, quantity)
- invoice.create(data)
- catalog.compatibility(itemA, itemB)

Response style: Clear, expert, short.
```

---

## 🏗️ Creating the Model (Ollama)

Example **Modelfile**:

```
FROM mistral
PARAMETER lora ./lora/weights.bin

SYSTEM """
<Insert system rules here>
"""
```

Build the model:

```
ollama create mybiz -f Modelfile
```

---

## 🔧 Backend API (Python example)

```
POST /api/agent
POST /api/stock/get
POST /api/stock/update
POST /api/invoice/create
POST /api/catalog/compatibility
```

---

## 🖥️ Frontend Integration

Call your backend which forwards user messages to Ollama:

```
POST /api/agent
{
  "message": "Is product X compatible with Y?"
}
```

---

## 📘 Next Steps

1. Add Modelfile
2. Add LoRA folder
3. Start backend with tool routes
4. Plug frontend UI
5. Test agent with real inventory + invoices

---

## 💬 Support

Ask in the chat: *"Add backend"*, *"Generate Modelfile"*, *"Create dataset for LoRA"*, etc.
