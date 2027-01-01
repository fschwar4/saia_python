# Proposal: Read the reasoning of an answer, and ask for a model's effort levels

**Status:** §2 implemented (2027-01-01), §3 and §4 not · **Scope:** `responses.py`, `models.py` · **Type:** feature (minor release)

---

## 1. Summary

| Idea | Recommendation |
|---|---|
| `reasoning_of(response)`: the thinking of a finished answer | Build it: small, and it fits next to `text_of`. Done. |
| The thinking of a stream | Leave it out at first (§3). |
| A query for the effort levels each model accepts | Do not build it (§4). |

## 2. `reasoning_of`

`text_of` skips the thinking on every route, which is right for an answer. To
read the thinking, a caller has to know where each route puts it:

| Route | Where the thinking is | Checked |
|---|---|---|
| `/chat/completions` | `choices[0].message.reasoning` | 2027-01-01, all 9 models that think |
| `/responses` | `output[type=reasoning].content[].text` (`reasoning_text`) | 2027-01-01, 5 models |
| `/messages` | `content[type=thinking].thinking` | 2027-01-01, 5 models |
| `/completions` | none | n/a |

Signature:

```python
def reasoning_of(response: Any) -> str:
    """Return the model's thinking, or "" when the answer holds none."""
```

- **Same input as `text_of`:** native dicts and SDK objects, on every route.
- **No warning for an empty result.** Most answers hold no thinking, so `""` is
  normal here; `text_of` warns because a missing answer is not.
- **Also reads `reasoning_content`,** the older name of the chat field in
  OpenAI-compatible servers. SAIA did not send it on 2027-01-01.
- **Skips `redacted_thinking` blocks and signatures** of the Messages format;
  they are not readable text.
- **Token counts need no helper.** On chat they are in
  `usage.completion_tokens_details.reasoning_tokens`.
- **Several blocks are separated by a blank line.** They are separate thoughts,
  unlike the parts of an answer, which `text_of` joins directly.

## 3. Streams

`iter_text` yields plain strings, so the thinking cannot be mixed in without
changing what callers get. Two ways are open:

- **A second iterator, `iter_reasoning(stream)`.** Simple, but a stream can be
  read only once, so a caller gets the thinking or the answer, not both.
- **An attribute on the text iterator, `TextIterator.reasoning`,** filled while
  the text is read, as `usage` is today. It keeps one pass over the stream and
  breaks nobody. A caller sees the thinking only in pieces they poll for.

The second way is the better one. It should wait for a real use: showing the
thinking live needs the order of both kinds of text, which neither way gives.

## 4. Effort levels per model

The listing (`GET /models`) does not name the levels. Its `output` field says
`thought` for most models that think, but not for `qwen3.6-35b-a3b`, which does
think. So a query would have to try each level on each model.

Reasons against it:

- **Cost:** 7 levels on 14 models are 98 requests, more than the 60 that SAIA
  allows in 10 seconds.
- **The answer misleads.** Models that never think accept every level, and the
  GLM models accept `none` but keep thinking. "Accepted" does not mean "has an
  effect", and the effect can be measured only roughly.
- **The error already says it.** A rejected level raises an `APIError` that names
  the accepted ones (though not always `none`), at the cost of one request and
  without generating anything.

The table in the quick start, dated, and that error message cover the need. This
changes if SAIA adds the levels to the model listing: then a reader for that
field is worth having.
