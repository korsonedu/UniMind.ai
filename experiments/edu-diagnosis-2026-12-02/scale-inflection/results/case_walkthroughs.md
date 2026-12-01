# Eedi 目录规模实测案例

共核对 250/250 条含金标运行轨迹，覆盖 50 个错项。
案例要求五档输出均通过结构核验，每个错项只展示一次。短目录命中要求金标排第 1 且模型确认匹配。
四层漏斗采用首轮 L2 Top-64、首轮 L3 Top-15 和终态 L4 的排名。模型推演和理由保留原文。

## L2 漏出 Top-64，短目录排名第 1

满足条件的错项共 7 个。按 3 条配额选取 3 条。

### 1577_B

**学科 / 知识点**　Volume and Capacity Units / Convert between cl and l

> \[
> 30 \text { centilitres }=\bigstar \text { litres }
> \]
> What should replace the star?

- **A**　\( 3000 \)
- **B**　\( 3 \)
- **C**　\( 0.3 \)
- **D**　\( 0.03 \)

**正确选项**　C　　**学生错选**　B

**Eedi 金标**　`187` Thinks there are 10cl in a litre

**四层漏斗金标名次**　L2 未列入，L3 未列入，L4 未列入。**L4 首选**　`944` When dividing involving a power of 10, gives an answer 10 times bigger than it should be

| 目录规模 | 金标在目录中的位置 | 金标输出名次 | 模型首选 | 目录匹配 |
| ---: | :--- | :--- | :--- | :--- |
| 20 | 11（中 1/3） | 1 | `187` Thinks there are 10cl in a litre | 是 |
| 50 | 43（后 1/3） | 1 | `187` Thinks there are 10cl in a litre | 是 |
| 100 | 40（中 1/3） | 1 | `187` Thinks there are 10cl in a litre | 是 |
| 300 | 287（后 1/3） | 2 | `619` Divided by 10 rather than 100 | 是 |
| 600 | 590（后 1/3） | 1 | `187` Thinks there are 10cl in a litre | 是 |

#### N = 20

**逆向错误推演**

> Correct conversion: 1 l = 100 cl, so 30 cl = 30 ÷ 100 l = 0.3 l. To obtain the selected wrong answer B (3), use the mistaken fact 1 l = 10 cl: 30 cl = 30 ÷ 10 l = 3 l. Check: 30 ÷ 10 = 3 exactly, so the wrong answer matches treating 10 cl as 1 l.

**首选理由**

> Entry [11] exactly explains the wrong result: using 1 litre = 10 centilitres gives 30 ÷ 10 = 3. Other listed entries either require an extra confusion or would produce 3000, 300, 0.3, or another value instead of 3.

#### N = 50

**逆向错误推演**

> Correct conversion: 1 L = 100 cl, so 30 cl ÷ 100 = 0.3 L, which is option C. To reproduce the selected wrong answer B, the student must have used 1 L = 10 cl: 30 cl ÷ 10 = 3 L. Checking: 3 L × 10 cl/L = 30 cl, so this exactly gives the chosen answer. Equivalently, multiplying 30 cl by 0.1 L/cl also gives 3 L, which is the same 10 cl per litre error.

**首选理由**

> Choice B is exactly reproduced by 30 cl ÷ 10 = 3 L, which is the conversion implied by catalog entry 43. The correct conversion is 30 cl ÷ 100 = 0.3 L, so entry 43 is the precise misconception.

#### N = 100

**逆向错误推演**

> Correct conversion: 1 litre = 100 centilitres, so 30 centilitres ÷ 100 = 0.3 litres. To obtain the student's answer 3, the calculation must be 30 ÷ 10 = 3, which corresponds to using 1 litre = 10 centilitres instead of 1 litre = 100 centilitres. Verification: 10 cl per litre × 3 litres = 30 cl, so this reasoning gives option B exactly.

**首选理由**

> Entry [40] directly states the needed faulty conversion, 10 cl in a litre, which produces 30 ÷ 10 = 3 and exactly matches option B. The next entries capture related volume-unit confusion or the correct/incorrect direction of conversion, but they do not explain the missing factor of 10 as specifically.

#### N = 300

**逆向错误推演**

> Correct conversion: 1 litre = 100 centilitres, so 30 cL = 30 ÷ 100 = 0.3 L. To get B = 3, the student must have divided by 10 instead of 100: 30 ÷ 10 = 3. This is equivalent to treating 1 litre as 10 centilitres or moving the decimal point one place instead of two. Check: 3 L = 300 cL, not 30 cL.

**首选理由**

> [15] directly describes the needed error: dividing by 10 rather than 100, since 30 ÷ 10 = 3 while the correct calculation is 30 ÷ 100 = 0.3. [287] is also very close because assuming 1 litre = 10 centilitres leads exactly to 3 L.

#### N = 600

**逆向错误推演**

> Correct conversion: 1 litre = 100 centilitres, so 30 cl = 30 ÷ 100 = 0.3 litres, which is option C. The student chose B, 3. Reconstructing the error: they divided 30 by 10 instead of 100, so 30 ÷ 10 = 3. This is equivalent to using the wrong fact that 1 litre = 10 centilitres. Checking B: if 1 litre = 10 cl, then 30 cl = 30 ÷ 10 = 3 litres, so the selected answer is exactly 10 times too large.

**首选理由**

> Entry [590] directly states the wrong conversion fact 10 cl = 1 litre, which makes 30 cl = 30 ÷ 10 = 3 litres. Entry [519] gives the same arithmetic slip of dividing by 10 rather than 100, so it is the next-best match.

### 1833_B

**学科 / 知识点**　Function Machines / Determine the function of a single function machine used to create an algebraic expression

> Tom and Katie are discussing this function machine ![A function machine with 3 rectangles in a row, joined by arrows pointing from left to right. The first rectangle on the left has "input" written above it and "m" written inside it. The middle rectangle is empty and the final rectangle has "output" written above it and "4m" written inside it.]() Tom says the function could be \( +3 m \)
>
> Katie says the function could be \( \times 4 \)
>
> Who do you agree with?

- **A**　Only Tom
- **B**　Only Katie
- **C**　Both Tom and Katie
- **D**　Neither is correct

**正确选项**　C　　**学生错选**　B

**Eedi 金标**　`436` Does not understand when like terms can be collected

**四层漏斗金标名次**　L2 未列入，L3 未列入，L4 未列入。**L4 首选**　`1866` Confuses additive and multiplicative relationships

| 目录规模 | 金标在目录中的位置 | 金标输出名次 | 模型首选 | 目录匹配 |
| ---: | :--- | :--- | :--- | :--- |
| 20 | 4（前 1/3） | 1 | `436` Does not understand when like terms can be collected | 是 |
| 50 | 2（前 1/3） | 1 | `436` Does not understand when like terms can be collected | 是 |
| 100 | 62（中 1/3） | 11 | `1205` Thinks a variable next to a number means addition rather than multiplication | 是 |
| 300 | 245（后 1/3） | 24 | `1205` Thinks a variable next to a number means addition rather than multiplication | 是 |
| 600 | 51（前 1/3） | 1 | `436` Does not understand when like terms can be collected | 是 |

#### N = 20

**逆向错误推演**

> Correctly, the machine takes input m. Katie's ×4 gives m × 4 = 4m, so Katie is valid. Tom's +3m gives m + 3m = 1m + 3m = 4m, so Tom is also valid. The student chose only Katie, so they must have rejected Tom's +3m. A likely incorrect step is failing to collect the like terms m and 3m as 4m, instead treating m + 3m as not equal to 4m or leaving/mis-simplifying it. That makes ×4 look like the only valid function, producing option B.

**首选理由**

> Entry [4] directly describes not understanding when like terms can be collected, which explains rejecting m + 3m = 4m while accepting m × 4 = 4m.

#### N = 50

**逆向错误推演**

> Correct check: Tom's rule +3m gives input m → m + 3m = (1 + 3)m = 4m, and Katie's rule ×4 gives m × 4 = 4m, so both work. To get option B, the student accepts m × 4 = 4m but rejects m + 3m = 4m, most plausibly by not collecting m and 3m as like terms or by misreading 3m as something other than 3 × m. If they evaluate m + 3m incorrectly, for example as 3m or as not simplifiable, Tom's rule appears not to produce 4m.

**首选理由**

> Entry [2] best explains the concrete rejection of Tom: verifying +3m requires collecting m and 3m, and failure to do so would make +3m seem not to give 4m. The catalog lacks an exact entry for not considering multiple possible one-step function rules, so [2] is the closest specific misconception.

#### N = 100

**逆向错误推演**

> Correct solution: input m. Katie's machine gives m × 4 = 4m. Tom's machine gives m + 3m = m + 3 × m = 4m. So both Tom and Katie are correct, option C. Student chose B, only Katie. A plausible wrong path is that the student misreads 3m as 3 + m instead of 3 × m. Then Tom's operation would be m + (3 + m) = 2m + 3, which is not 4m, so they reject Tom. Katie's operation m × 4 = 4m still works, so they choose only Katie. This verifies the selected wrong option B.

**首选理由**

> Entry [13] best explains the concrete error: if 3m is interpreted as 3 + m, then m + 3m becomes m + 3 + m = 2m + 3, not 4m, so the student rejects Tom while accepting ×4.

#### N = 300

**逆向错误推演**

> Correct comparison: Tom's machine on input m gives m + 3m = m + 3 × m = 4m, and Katie's machine gives m × 4 = 4m, so both are correct. To end at only Katie, the student likely reads 3m as 3 + m rather than 3 × m. Then Tom's output is m + (3 + m) = 2m + 3, which is not 4m, so Tom is rejected while Katie still gives 4m. Verification: 2m + 3 ≠ 4m in general, so this error exactly explains choosing Only Katie.

**首选理由**

> Entry 165 directly explains reading 3m as 3 + m, which makes Tom's machine produce m + 3 + m = 2m + 3 rather than 4m, so only Katie appears correct.

#### N = 600

**逆向错误推演**

> Correct working: for input m, Tom’s +3m gives m + 3m = 4m, and Katie’s ×4 gives m × 4 = 4m, so both functions work (option C). The student chooses only Katie, so they must believe Tom’s machine does not give 4m. A plausible wrong path is failing to collect like terms: m + 3m is not simplified to (1 + 3)m = 4m, so Tom is rejected. Another possible wrong path is misreading 3m as 3 + m, giving m + 3m = m + 3 + m = 2m + 3, which is not 4m. Verification: m + 3m = 4m and m × 4 = 4m are both correct.

**首选理由**

> The closest specific explanation is [51]: rejecting +3m follows from not combining m and 3m as like terms to get 4m. A notation misread such as [77] or the broader additive/multiplicative confusion [62] is possible, but those are less directly tied to the algebra step m + 3m = 4m.

### 852_B

**学科 / 知识点**　Plotting Lines from Tables of Values / Given a positive y value, find an x value in a table of values for lines in the form y = mx + c

> This is a part of the table of values for the equation
> \[
> y=3 x
> \] ![A table with two rows and two columns. The top left box has 'x', top right has a star, the bottom left box has 'y', bottom right has '-1'. ]() What should replace the star?

- **A**　\( -3 \)
- **B**　\( -0.3 \)
- **C**　\( -\frac{1}{3} \)
- **D**　There is no possible solution

**正确选项**　C　　**学生错选**　B

**Eedi 金标**　`2515` Rounds too early in calculation

**四层漏斗金标名次**　L2 未列入，L3 未列入，L4 未列入。**L4 首选**　`2242` Converts a fraction to a decimal by placing the denominator after the decimal point

| 目录规模 | 金标在目录中的位置 | 金标输出名次 | 模型首选 | 目录匹配 |
| ---: | :--- | :--- | :--- | :--- |
| 20 | 6（前 1/3） | 1 | `2515` Rounds too early in calculation | 是 |
| 50 | 19（中 1/3） | 1 | `2515` Rounds too early in calculation | 是 |
| 100 | 63（中 1/3） | 1 | `2515` Rounds too early in calculation | 是 |
| 300 | 139（中 1/3） | 1 | `2515` Rounds too early in calculation | 否 |
| 600 | 12（前 1/3） | 2 | `613` Thinks 0.3 = 1/3 | 是 |

#### N = 20

**逆向错误推演**

> Given y = -1, substitute into y = 3x: -1 = 3x. Dividing both sides by 3 gives x = -1 ÷ 3 = -0.333..., which is exactly -1/3. The selected answer -0.3 is -1/3 rounded or truncated to one decimal place, so the student stopped at an approximate decimal instead of keeping the exact fraction. Checking: 3 × (-0.3) = -0.9, not -1, while 3 × (-1/3) = -1.

**首选理由**

> Entry [6] best explains the rounded/truncated decimal -0.3, although the catalog does not have a precise entry for treating -1/3 as -0.3. The other high-ranked entries relate to solving equations incorrectly but would more naturally produce -3 or -1 rather than -0.3.

#### N = 50

**逆向错误推演**

> Correctly, y=3x and y=-1 gives -1=3x, so x=-1÷3=-1/3. The selected answer -0.3 results if -1/3 is replaced by a one-decimal approximation, effectively treating 1/3 as 0.3 and writing -0.3. Verification: 3×(-0.3)=-0.9, which is not -1, so -0.3 does not satisfy y=3x; the exact value -1/3 is needed.

**首选理由**

> Entry [19] is the best fit because -0.3 is a premature one-decimal approximation of the exact value -1/3. The catalog does not have a more specific entry for mistakenly treating 1/3 as 0.3.

#### N = 100

**逆向错误推演**

> The table gives y = -1 and asks for the matching x in y = 3x. Correctly, -1 = 3 × x, so x = -1 ÷ 3 = -1/3 (option C). The student chose -0.3, which is -1/3 rounded or truncated to one decimal place: -1 ÷ 3 = -0.333... ≈ -0.3. Check: 3 × (-0.3) = -0.9, not -1, while 3 × (-1/3) = -1.

**首选理由**

> Entry [63] is the closest match because the chosen answer -0.3 is -1/3 rounded or truncated to one decimal place, though the catalog wording says 'rounds too early' rather than 'rounds or truncates the final answer'.

#### N = 300

**逆向错误推演**

> Correctly, y = 3x and y = -1 gives -1 = 3x, so x = -1 ÷ 3 = -1/3. To obtain the selected B, the student performs that division but evaluates -1 ÷ 3 as -0.3, replacing 1/3 by 0.3 or rounding/truncating -0.333... to one decimal place. Check: 3 × (-0.3) = -0.9, not -1, so -0.3 is only an approximation and does not satisfy the table exactly.

**首选理由**

> No catalog entry directly states miswriting 1/3 as 0.3; [139] is closest because -1/3 ≈ -0.333... and choosing -0.3 is a one-decimal-place rounding or truncation. The other division-operation entries are less specific because they would produce -3 or another value, not -0.3.

#### N = 600

**逆向错误推演**

> From y=3x and y=-1, substitute to get -1=3x. Dividing both sides by 3 gives x=-1÷3=-1/3. The chosen answer -0.3 follows if the student treats 1/3 as 0.3, so -1÷3 is written as -0.3 instead of -1/3. Verification: 3×(-0.3)=-0.9, not -1, whereas 3×(-1/3)=-1.

**首选理由**

> Entry [352] directly states the decimal-fraction confusion 0.3 = 1/3, which exactly turns the correct -1/3 into the selected -0.3. Entry [12] is a weaker alternative because rounding -0.333... to one decimal place would also give -0.3.

## L4 排名第 2–5，短目录升至第 1

满足条件的错项共 11 个。按 3 条配额选取 3 条。

### 31_C

**学科 / 知识点**　Length Units / Convert between cm and m

> \[450 \mathrm{~cm}=\] \[\square \mathrm{~m}\] 

- **A**　\( 4.5 \)
- **B**　\( 45 \)
- **C**　\( 5 \)
- **D**　\( 45000 \)

**正确选项**　A　　**学生错选**　C

**Eedi 金标**　`1272` Gives a rounded whole number instead of a decimal

**四层漏斗金标名次**　L2 28，L3 3，L4 3。**L4 首选**　`1151` Believes they can round when converting units

| 目录规模 | 金标在目录中的位置 | 金标输出名次 | 模型首选 | 目录匹配 |
| ---: | :--- | :--- | :--- | :--- |
| 20 | 3（前 1/3） | 1 | `1272` Gives a rounded whole number instead of a decimal | 是 |
| 50 | 50（后 1/3） | 1 | `1272` Gives a rounded whole number instead of a decimal | 是 |
| 100 | 39（中 1/3） | 1 | `1272` Gives a rounded whole number instead of a decimal | 是 |
| 300 | 103（中 1/3） | 1 | `1272` Gives a rounded whole number instead of a decimal | 是 |
| 600 | 331（中 1/3） | 2 | `1151` Believes they can round when converting units | 是 |

#### N = 20

**逆向错误推演**

> Correct conversion: 100 cm = 1 m, so 450 cm ÷ 100 = 4.5 m. To get 5, the student likely divided correctly but rounded 4.5 m to the nearest whole metre, or rounded 450 cm to 500 cm before converting: 500 ÷ 100 = 5. This verifies that the selected answer 5 comes from rounding rather than using the exact decimal conversion.

**首选理由**

> Entry [3] directly explains how the correct decimal result 4.5 m becomes the selected whole-number answer 5 m by rounding. Entry [13] is a slightly broader statement of the same rounding belief during unit conversion.

#### N = 50

**逆向错误推演**

> The correct path is 450 cm ÷ 100 = 4.5 m. To reach 5 m, the student likely computed 4.5 m and then rounded it to the nearest whole metre: 4.5 m ≈ 5 m. Verification: 5 m = 5 × 100 = 500 cm, which is not 450 cm, so the rounding changed the value by 50 cm.

**首选理由**

> Entry [50] directly explains C = 5: the exact conversion is 4.5 m, and 5 is what you get if that decimal is rounded to a whole number. Entry [23] is a broader version of the same rounding behavior.

#### N = 100

**逆向错误推演**

> Correct conversion: 450 cm ÷ 100 = 4.5 m. To get option C, the student converts 450 cm to 4.5 m but then treats the answer as a whole-number measurement and rounds 4.5 m to the nearest whole metre, giving 5 m. Check: 4.5 is closer to 5 than to 4, so the mistaken path exactly produces C, not A.

**首选理由**

> Entry [39] directly describes replacing the decimal 4.5 with the rounded whole number 5. Entry [29] is related because it involves rounding during unit conversion, but it is broader and less specific than [39].

#### N = 300

**逆向错误推演**

> Correct conversion: 450 cm = 450 ÷ 100 m = 4.5 m. To get option C, a student could divide correctly to 4.5 m, then round 4.5 m to the nearest whole metre and write 5 m; equivalently, they could round 450 cm to 500 cm first and then convert 500 ÷ 100 = 5 m. Check: 4.5 rounds to 5, and 500 cm = 5 m, so the selected wrong answer C is consistent with rounding rather than keeping the exact decimal conversion.

**首选理由**

> [103] directly matches giving 5 instead of the exact decimal 4.5; after 450 ÷ 100 = 4.5, rounding to the nearest whole number yields 5.

#### N = 600

**逆向错误推演**

> The correct conversion is 450 cm ÷ 100 = 4.5 m. To obtain 5 m, the student likely rounds the correct result 4.5 m to the nearest whole metre: 4.5 → 5. Equivalently, they may round 450 cm to 500 cm first, then compute 500 ÷ 100 = 5. Check: 5 m = 500 cm, which is not equal to 450 cm; the exact answer is 4.5 m. Wrong conversion factors do not give 5: using 10 cm per metre gives 45, and multiplying by 100 gives 45000.

**首选理由**

> The answer 5 is exactly the correct conversion 4.5 m rounded to the nearest whole metre, so [574] best captures rounding during a unit conversion; [331] is the closely related description of giving a whole-number answer instead of the decimal.

### 497_A

**学科 / 知识点**　Line Symmetry / Identify or mark lines of symmetry on a shape

> ![A rectangle]() How many lines of symmetry does this shape have?

- **A**　\( 0 \)
- **B**　\( 1 \)
- **C**　\( 2 \)
- **D**　\( 4 \)

**正确选项**　C　　**学生错选**　A

**Eedi 金标**　`576` Cannot identify a line of symmetry in a simple shape

**四层漏斗金标名次**　L2 6，L3 9，L4 3。**L4 首选**　`470` Cannot reflect shape when line of symmetry is diagonal

| 目录规模 | 金标在目录中的位置 | 金标输出名次 | 模型首选 | 目录匹配 |
| ---: | :--- | :--- | :--- | :--- |
| 20 | 10（中 1/3） | 1 | `576` Cannot identify a line of symmetry in a simple shape | 是 |
| 50 | 1（前 1/3） | 1 | `576` Cannot identify a line of symmetry in a simple shape | 是 |
| 100 | 93（后 1/3） | 2 | `2213` Assumes regular shape refers only to a square | 是 |
| 300 | 291（后 1/3） | 1 | `576` Cannot identify a line of symmetry in a simple shape | 是 |
| 600 | 230（中 1/3） | 1 | `576` Cannot identify a line of symmetry in a simple shape | 是 |

#### N = 20

**逆向错误推演**

> A non-square rectangle has 2 lines of symmetry, not 0: a vertical line through the midpoints of the top and bottom sides and a horizontal line through the midpoints of the left and right sides. To reach A = 0, the student must overlook or reject both midlines; a likely path is checking only the diagonals, where reflection swaps unequal adjacent sides and therefore fails, then concluding that no line works. This reconstructs 0 from rejecting the valid midlines while verifying that the diagonals are not symmetries; there is no arithmetic step to check.

**首选理由**

> Choosing 0 means no mirror line was recognized; entry [10] directly describes failing to identify a line of symmetry in a simple shape, and [4] is the same failure phrased as not identifying a mirror line. The diagonal-specific entries are weaker because they explain rejecting diagonals but not necessarily missing the two valid midlines, and the catalog lacks an exact entry for only checking diagonals and forgetting midlines.

#### N = 50

**逆向错误推演**

> A non-square rectangle has 2 lines of symmetry: the vertical midline through the top and bottom sides and the horizontal midline through the left and right sides. The diagonals are not lines of symmetry because the rectangle's side lengths are unequal. If the student tests only the diagonals, finds they do not work, and overlooks the two midlines, they conclude there are 0 lines of symmetry. Choice A is 0, but the correct count is 2, choice C.

**首选理由**

> Entry [1] directly explains choosing 0 by failing to identify any line of symmetry in a simple shape such as a rectangle; the rectangle actually has 2 lines of symmetry, not 0.

#### N = 100

**逆向错误推演**

> A rectangle has 2 lines of symmetry: a vertical midline through the midpoints of the top and bottom sides, and a horizontal midline through the midpoints of the left and right sides. Folding across either midline maps the rectangle onto itself, so the correct count is 2. To get 0, the student likely treats the rectangle as not symmetric because it is not a square, or tests only the two diagonals; the diagonal of a non-square rectangle does not fold the corners onto matching corners, so they reject all mirror lines and never test the two midlines. That incorrect process yields 0 instead of 2.

**首选理由**

> Entry 15 gives a specific route to 0 by treating only a square as regularly symmetric, while entry 93 directly describes failing to identify any line of symmetry in a simple shape. Together they best explain why the student counted 0 for a rectangle.

#### N = 300

**逆向错误推演**

> Correct solution: a non-square rectangle has 2 lines of symmetry, the vertical midline and the horizontal midline. The diagonals are not lines of symmetry because reflecting across a diagonal swaps the longer and shorter side directions, so the image does not match the original. To get the student's answer 0, the student failed to see or test the two valid midlines and concluded there were no symmetry lines. Check: the actual count is 2, so choosing A (0) means both valid symmetry lines were missed or rejected.

**首选理由**

> The first-ranked entry [291] directly describes being unable to identify a line of symmetry in a simple shape, which matches the student missing both valid rectangle midlines and answering 0.

#### N = 600

**逆向错误推演**

> Correct solution: a non-square rectangle has 2 lines of symmetry, the vertical line through the midpoints of the top and bottom sides and the horizontal line through the midpoints of the left and right sides. A plausible wrong path to 0 is that the student tests only the two corner-to-corner diagonals; folding along either diagonal does not map the rectangle onto itself because a short side would land on a long side. The student rejects those diagonal folds and concludes there are no lines of symmetry, overlooking the two midpoint folds. Verification: folding along either midpoint line does map the rectangle exactly onto itself, so 0 is incorrect and 2 is correct.

**首选理由**

> Entry [230] most directly describes failing to identify any line of symmetry in a simple shape, which matches the student selecting 0 for a rectangle. The catalog lacks an exact entry for 'overlooks the two midpoint symmetry lines and checks only diagonals,' so the remaining entries are broader or less specific.

### 896_B

**学科 / 知识点**　Writing Expressions / Given an equation, form  or identify related equations

> Tom and Katie are discussing this equation:
> \[
> x+y=12
> \] Tom uses the equation to write:
> \[
> 3 x+3 y=36
> \] Katie uses the equation to write:
> \[
> x+2 y=24
> \] Who has written a related linear equation?

- **A**　Only Tom
- **B**　Only
  Katie
- **C**　Both Tom and Katie
- **D**　Neither is correct

**正确选项**　A　　**学生错选**　B

**Eedi 金标**　`340` Does not understand that when multiplying both sides of an equation by an amount every term must be multiplied by the same amount

**四层漏斗金标名次**　L2 1，L3 1，L4 3。**L4 首选**　`245` Does not realise that to maintain balance in an equation they must add or subtract the same amount from both sides

| 目录规模 | 金标在目录中的位置 | 金标输出名次 | 模型首选 | 目录匹配 |
| ---: | :--- | :--- | :--- | :--- |
| 20 | 3（前 1/3） | 1 | `340` Does not understand that when multiplying both sides of an equation by an amount every term must be multiplied by the same amount | 是 |
| 50 | 31（中 1/3） | 1 | `340` Does not understand that when multiplying both sides of an equation by an amount every term must be multiplied by the same amount | 是 |
| 100 | 69（后 1/3） | 1 | `340` Does not understand that when multiplying both sides of an equation by an amount every term must be multiplied by the same amount | 是 |
| 300 | 299（后 1/3） | 1 | `340` Does not understand that when multiplying both sides of an equation by an amount every term must be multiplied by the same amount | 是 |
| 600 | 89（前 1/3） | 1 | `340` Does not understand that when multiplying both sides of an equation by an amount every term must be multiplied by the same amount | 是 |

#### N = 20

**逆向错误推演**

> Correct check: Tom multiplied both sides of x+y=12 by 3, giving 3(x+y)=36, so 3x+3y=36. Katie's equation x+2y=24 is not equivalent: multiplying x+y=12 by 2 gives 2x+2y=24, not x+2y=24. A student choosing B can arrive at Katie's form by multiplying only the y term and the right-hand side by 2 while leaving x unchanged: x+2y=24. This is invalid; for example, (12,0) satisfies x+y=12 but gives 12+2×0=12, not 24 in Katie's equation.

**首选理由**

> Entry [3] directly explains why Katie's x+2y=24 is wrongly accepted: scaling x+y=12 by 2 should produce 2x+2y=24, so leaving x unchanged shows failure to multiply every term by the same amount.

#### N = 50

**逆向错误推演**

> Correct check: x+y=12. Multiplying both sides by 3 gives 3(x+y)=3×12, so 3x+3y=36; therefore Tom's equation is a valid related equation. Katie's x+2y=24 would require keeping x unchanged, replacing y with 2y, and doubling only the right side: x+2y=24. That is not an equivalent transformation because doubling the whole equation should give 2x+2y=24. A counterexample is x=12, y=0: x+y=12 is true, but x+2y=12, not 24. Choosing B therefore matches accepting the partial transformation in Katie's equation while rejecting Tom's correct full multiplication.

**首选理由**

> [31] directly explains Katie's x+2y=24 as doubling y and the right side but failing to double x. It also fits the student's choice because Tom's correct equation was produced by multiplying every term by 3.

#### N = 100

**逆向错误推演**

> The correct relationship is x+y=12, so multiplying both sides by 3 gives 3x+3y=36; Tom's equation is valid. Katie's equation x+2y=24 would come from multiplying only the y-term and the right side by 2 while leaving x unchanged, so it is not equivalent to x+y=12. For example, x=12 and y=0 satisfies x+y=12 but gives 12+2×0=12, not 24, in Katie's equation. Choosing B means the student accepted Katie's partially scaled equation as related and rejected Tom's fully scaled equation.

**首选理由**

> Entry [69] best explains the concrete faulty transformation: Katie's x+2y=24 comes from scaling the y-term and 24 by 2 but not the x-term, which is exactly failing to multiply every term when multiplying both sides. Entry [42] also explains why Tom's valid full scaling might be rejected.

#### N = 300

**逆向错误推演**

> Correct solution: x+y=12. Tom multiplies every term by 3: 3(x+y)=3×12, so 3x+3y=36; this is equivalent and related. Katie’s equation x+2y=24 is not equivalent. To match the student’s choice B, suppose the student scales by 2 but applies the factor only to y and the constant: x+(2×y)=2×12, giving x+2y=24, exactly Katie’s equation. They then treat this partial scaling as the related equation and reject Tom’s full scaling. Verification with a counterexample: x=12, y=0 satisfies x+y=12, but in Katie’s equation 12+2×0=12, not 24; Tom’s equation gives 3×12+3×0=36. So Katie’s equation is not a valid related equation; only Tom is correct.

**首选理由**

> [299] best explains the concrete wrong equation Katie wrote: x+2y=24 results from multiplying y and 12 by 2 but not x. [39] is next because the student also fails to recognize Tom’s full multiplication by 3 as a valid related equation; no entry exactly captures choosing only the invalid partial scaling over the valid multiple.

#### N = 600

**逆向错误推演**

> Correct solve: x+y=12. Tom's equation 3x+3y=36 is 3(x+y)=3×12, so it is equivalent and related. Katie's equation x+2y=24 is not equivalent: subtracting x+y=12 gives y=12, so it only agrees at (0,12); for example (12,0) gives 12+0=12≠24. Reverse path to B: the student sees Katie's y coefficient going from 1 to 2 and the right side from 12 to 24, both ×2, and treats that as a valid scaling even though x is unchanged. They then reject Tom because both variable terms were multiplied by 3, perhaps thinking that only one term should change or that Tom has merely repeated the same equation rather than formed a related one. Check: accepting Katie gives B only if Tom is also rejected, and the partial-multiplication acceptance is exactly the invalid step in Katie's equation.

**首选理由**

> Entry [89] is the closest because it exactly describes Katie's invalid step: the y-term and right-hand side are multiplied by 2 but x is not. It explains why the student accepted Katie; the rejection of Tom's valid all-term scaling is less directly covered, so confidence is medium.

## 短目录排名第 1，长目录跌出第 1

满足条件的错项共 17 个。按 4 条配额选取 4 条。

### 1716_D

**学科 / 知识点**　Expanding Double Brackets / Expand two brackets with linear terms in the form (ax + b)(x + c)

> When you multiply out the brackets and simplify, what replaces the triangle?
> \(
> (3 m+2)(m-2) \equiv \bigstar \ m^{2} \triangle \  m \bigcirc
> \)

- **A**　\(
  \triangle=+0
  \)
  (no \( \mathrm{m} \) term)
- **B**　\( \triangle=-4 \)
- **C**　\( \triangle=+8 \)
- **D**　\( \triangle=+4 \)

**正确选项**　B　　**学生错选**　D

**Eedi 金标**　`2225` Thinks signs are interchangeable when adding or subtracting positive and negative numbers

**四层漏斗金标名次**　L2 4，L3 8，L4 2。**L4 首选**　`795` Ignores the negative signs when adding positive and negative numbers

| 目录规模 | 金标在目录中的位置 | 金标输出名次 | 模型首选 | 目录匹配 |
| ---: | :--- | :--- | :--- | :--- |
| 20 | 12（中 1/3） | 1 | `2225` Thinks signs are interchangeable when adding or subtracting positive and negative numbers | 是 |
| 50 | 46（后 1/3） | 1 | `2225` Thinks signs are interchangeable when adding or subtracting positive and negative numbers | 是 |
| 100 | 77（后 1/3） | 2 | `1380` When collecting like terms, assigns positivity or negativity incorrectly. | 是 |
| 300 | 53（前 1/3） | 2 | `1380` When collecting like terms, assigns positivity or negativity incorrectly. | 是 |
| 600 | 80（前 1/3） | 未列入（返回 20 项） | `1380` When collecting like terms, assigns positivity or negativity incorrectly. | 是 |

#### N = 20

**逆向错误推演**

> Correct expansion: (3m + 2)(m - 2) = 3m² - 6m + 2m - 4 = 3m² - 4m - 4, so △ = -4 (option B). To reach the student's +4, they likely formed -6m + 2m and then combined it as 6m - 2m = +4m, ignoring the negative sign on the larger m-term. Check: -6m + 2m = -4m, not +4m; +4 corresponds to option D.

**首选理由**

> [12] precisely explains combining -6m + 2m as +4m through incorrect handling of opposite signs. [15] and [3] are related sign errors, but they would more naturally produce +8m or another coefficient, not +4m.

#### N = 50

**逆向错误推演**

> Correct expansion: (3m + 2)(m - 2) = 3m × m + 3m × (-2) + 2 × m + 2 × (-2) = 3m² − 6m + 2m − 4 = 3m² − 4m − 4, so triangle = -4, which is option B. To reach option D triangle = +4, the student must combine the two cross terms as −6m + 2m = +4m. This is checked by computing 6m − 2m = 4m and assigning a positive sign, instead of keeping −6 + 2 = −4.

**首选理由**

> The selected answer +4 is most directly explained by treating −6m + 2m as +4m, which is the signed-addition error in [46]. Expanding-specific entries such as [39] and [22] are plausible but less precise because they do not by themselves force the positive sign of the result.

#### N = 100

**逆向错误推演**

> Correct expansion: (3m + 2)(m − 2) = 3m × m + 3m × (−2) + 2 × m + 2 × (−2) = 3m² − 6m + 2m − 4 = 3m² − 4m − 4, so triangle = −4. To obtain +4, the student likely computed the middle products as −6m and +2m but then mishandled the signs while collecting: changing −6m + 2m into +6m − 2m = +4m. This yields 3m² + 4m − 4, matching option D.

**首选理由**

> Entry [11] directly captures the specific sign error needed: the correct cross terms are −6m and +2m, but combining them as +6m − 2m = +4m produces the chosen +4. Entries about ignoring a negative sign during expansion alone would more naturally give +8m, option C, rather than +4m.

#### N = 300

**逆向错误推演**

> Correct expansion: (3m + 2)(m − 2) = 3m² − 6m + 2m − 4 = 3m² − 4m − 4, so △ = −4. To reach the student's △ = +4, the cross terms must be formed as −6m and +2m but then combined with the wrong sign: treating −6m + 2m as +(6 − 2)m = +4m instead of −4m. Verification: the correct coefficient is −6 + 2 = −4, not +4; the constant term is 2 × (−2) = −4.

**首选理由**

> Entry [266] directly explains the observed final step: the correctly formed cross terms −6m and +2m are collected as +4m instead of −4m. Other entries are less exact because simply ignoring a negative during the multiplication would usually lead to +8m, not +4m.

#### N = 600

**逆向错误推演**

> Correct expansion: (3m + 2)(m - 2) = 3m × m + 3m × (-2) + 2 × m + 2 × (-2) = 3m² - 6m + 2m - 4 = 3m² - 4m - 4, so triangle = -4. To get +4, a student likely combines the m-terms as -6m + 2m = +4m: they compute 6 - 2 = 4 but assign a positive sign. Check with m = 1: (3 + 2)(1 - 2) = 5 × (-1) = -5, while 3m² + 4m - 4 gives 3 + 4 - 4 = 3, so +4 does not match the expansion.

**首选理由**

> Entry [504] directly matches the likely error: the m-terms are -6m and +2m, and making 6 - 2 = 4 with a positive sign gives +4m. A product-sign error such as [259] would more naturally lead to +8m, so it is ranked lower.

### 1577_A

**学科 / 知识点**　Volume and Capacity Units / Convert between cl and l

> \[
> 30 \text { centilitres }=\bigstar \text { litres }
> \]
> What should replace the star?

- **A**　\( 3000 \)
- **B**　\( 3 \)
- **C**　\( 0.3 \)
- **D**　\( 0.03 \)

**正确选项**　C　　**学生错选**　A

**Eedi 金标**　`1651` Multiplies when converting to a larger unit

**四层漏斗金标名次**　L2 6，L3 2，L4 2。**L4 首选**　`1204` Multiplied by 100 rather than divided by 100

| 目录规模 | 金标在目录中的位置 | 金标输出名次 | 模型首选 | 目录匹配 |
| ---: | :--- | :--- | :--- | :--- |
| 20 | 7（中 1/3） | 1 | `1651` Multiplies when converting to a larger unit | 是 |
| 50 | 28（中 1/3） | 1 | `1651` Multiplies when converting to a larger unit | 是 |
| 100 | 2（前 1/3） | 1 | `1651` Multiplies when converting to a larger unit | 是 |
| 300 | 85（前 1/3） | 2 | `1204` Multiplied by 100 rather than divided by 100 | 是 |
| 600 | 232（中 1/3） | 2 | `1204` Multiplied by 100 rather than divided by 100 | 是 |

#### N = 20

**逆向错误推演**

> Correct conversion: 1 litre = 100 centilitres, so 30 cl ÷ 100 = 0.3 l. To get option A, the student instead computes 30 × 100 = 3000, using the correct cl-to-l factor of 100 but multiplying when converting from the smaller unit to the larger unit. Verification: 30 × 100 = 3000 exactly matches option A.

**首选理由**

> Entry [7] directly explains the concrete error: multiplying when converting to a larger unit, and 30 × 100 = 3000 matches option A exactly. Entry [5] is the inverse-operation misconception, while [17] and [1] involve cl/l or cl/ml factor confusion but do not by themselves produce 3000.

#### N = 50

**逆向错误推演**

> Correct conversion: 1 litre = 100 centilitres, so 30 centilitres ÷ 100 = 0.3 litres. The wrong answer 3000 comes from doing the inverse operation: 30 × 100 = 3000. This is consistent with multiplying by the conversion factor when converting from a smaller unit, centilitres, to a larger unit, litres, instead of dividing.

**首选理由**

> Entry [28] directly explains the concrete error: the student multiplied by 100 while converting centilitres to litres, a larger unit. The other conversion entries either reverse the direction or involve different centilitre, millilitre, and litre relationships that do not produce 3000.

#### N = 100

**逆向错误推演**

> 1 L = 100 cL, so 30 cL = 30 ÷ 100 L = 0.3 L. The wrong answer A is 3000; this is obtained by 30 × 100 = 3000, using multiplication by 100 instead of division by 100. Verification: 30 × 100 = 3000 exactly matches A, while the correct calculation gives 0.3, option C.

**首选理由**

> Entry [2] directly explains the answer: converting 30 cL to L requires dividing by 100, but multiplying by 100 gives 3000, matching option A. No catalog entry states the exact false equivalence 1 cL = 100 L, so [2] is the most specific available explanation.

#### N = 300

**逆向错误推演**

> Correct conversion: 1 litre = 100 centilitres, so 30 centilitres ÷ 100 = 0.3 litres, which is option C. To obtain option A, the student computes 30 × 100 = 3000, i.e. applies the conversion factor in the wrong direction. Verification: 3000 litres = 3000 × 100 = 300000 centilitres, not 30 centilitres, so the multiplication path is inconsistent with the original quantity.

**首选理由**

> Entry [23] directly matches the concrete error: multiplying by 100 rather than dividing by 100 gives 30 × 100 = 3000. The next entries describe the same conversion-direction mistake more generally, while the later entries concern other capacity-unit confusions that do not produce exactly 3000.

#### N = 600

**逆向错误推演**

> Correct conversion: 1 litre = 100 centilitres, so 30 cl ÷ 100 = 0.3 litres. The student's answer 3000 comes from using the conversion factor in the wrong direction: 30 cl × 100 = 3000, as if 1 cl = 100 litres rather than 1 litre = 100 cl. Check: 30 × 100 = 3000 exactly.

**首选理由**

> [163] directly describes the concrete error: multiplying by 100 rather than dividing by 100, which gives 30 × 100 = 3000 instead of 30 ÷ 100 = 0.3.

### 1716_C

**学科 / 知识点**　Expanding Double Brackets / Expand two brackets with linear terms in the form (ax + b)(x + c)

> When you multiply out the brackets and simplify, what replaces the triangle?
> \(
> (3 m+2)(m-2) \equiv \bigstar \ m^{2} \triangle \  m \bigcirc
> \)

- **A**　\(
  \triangle=+0
  \)
  (no \( \mathrm{m} \) term)
- **B**　\( \triangle=-4 \)
- **C**　\( \triangle=+8 \)
- **D**　\( \triangle=+4 \)

**正确选项**　B　　**学生错选**　C

**Eedi 金标**　`974` Believes multiplying a positive by a negative gives a positive answer

**四层漏斗金标名次**　L2 未列入，L3 未列入，L4 未列入。**L4 首选**　`2046` When collecting like terms, treats subtractions as if they are additions

| 目录规模 | 金标在目录中的位置 | 金标输出名次 | 模型首选 | 目录匹配 |
| ---: | :--- | :--- | :--- | :--- |
| 20 | 9（中 1/3） | 1 | `974` Believes multiplying a positive by a negative gives a positive answer | 是 |
| 50 | 43（后 1/3） | 1 | `974` Believes multiplying a positive by a negative gives a positive answer | 是 |
| 100 | 38（中 1/3） | 1 | `974` Believes multiplying a positive by a negative gives a positive answer | 是 |
| 300 | 105（中 1/3） | 2 | `583` Ignores negative sign when expanding bracket | 是 |
| 600 | 79（前 1/3） | 2 | `583` Ignores negative sign when expanding bracket | 是 |

#### N = 20

**逆向错误推演**

> Correct expansion: (3m+2)(m−2)=3m²−6m+2m−4=3m²−4m−4, so △=−4. To get △=+8, the likely error is computing 3m×(−2) as +6m instead of −6m, then adding the other cross term 2×m=2m to get 6m+2m=+8m.

**首选理由**

> The answer +8 is exactly produced by treating 3m×(−2) as +6m and then adding 2m, which matches entry [9]’s positive-by-negative sign error. Entry [20] is close, but it is less specific about which sign rule was misapplied.

#### N = 50

**逆向错误推演**

> Correct expansion: (3m + 2)(m - 2) = 3m × m + 3m × (-2) + 2 × m + 2 × (-2) = 3m² - 6m + 2m - 4 = 3m² - 4m - 4, so the m coefficient is -4. To obtain +8 instead, the student must turn 3m × (-2) into +6m rather than -6m, then add the inner product +2m: +6m + 2m = +8m. This gives triangle = +8, exactly option C, not the correct -4.

**首选理由**

> Entry [43] most directly explains the concrete sign error: treating 3m × (-2) as +6m, which then combines with +2m to give +8m. Entry [28] is a close alternative because it describes ignoring the negative sign during expansion.

#### N = 100

**逆向错误推演**

> Correct expansion: (3m+2)(m-2) = 3m×m + 3m×(-2) + 2×m + 2×(-2) = 3m² - 6m + 2m - 4 = 3m² - 4m - 4, so triangle=-4. To get triangle=+8, the student must treat the cross term 3m×(-2) as +6m and then add +2m: 3m²+6m+2m-4 = 3m²+8m-4. This gives an m coefficient of +8, matching option C.

**首选理由**

> Option C gives +8m. This is directly produced by treating 3m×(-2) as +6m and then adding +2m, which matches entry [38] that a positive times a negative is positive. Entry [58] is also close, but [38] specifies the precise multiplication sign error that yields +8.

#### N = 300

**逆向错误推演**

> Correct expansion: (3m + 2)(m - 2) = 3m × m + 3m × (-2) + 2 × m + 2 × (-2) = 3m² - 6m + 2m - 4 = 3m² - 4m - 4, so triangle = -4. To reach the student's +8, the likely wrong step is 3m × (-2) = +6m instead of -6m; then +6m + 2m = +8m, giving triangle = +8. The constant 2 × (-2) = -4 is unaffected, matching option C.

**首选理由**

> Entry [287] is the most specific match because it exactly describes ignoring a negative sign while expanding a bracket, which changes -6m into +6m and leads to +8m. Entries [105] and [294] capture the same sign-rule error more generally.

#### N = 600

**逆向错误推演**

> Correct expansion: (3m+2)(m-2) = 3m × m + 3m × (-2) + 2 × m + 2 × (-2) = 3m² - 6m + 2m - 4 = 3m² - 4m - 4, so the coefficient of m is -4. To obtain the student's answer +8, the cross-term 3m × (-2) must be treated as +6m rather than -6m, giving 3m² + 6m + 2m - 4 = 3m² + 8m - 4; therefore triangle = +8. Equivalently, the student may have collected -6m + 2m incorrectly as +6m + 2m = +8m.

**首选理由**

> The student's +8m is exactly produced by ignoring the negative sign on 3m × (-2) and then combining the cross terms as +6m + 2m, so [439] is the most specific match; [79] gives the same sign-rule explanation more generally.

### 519_D

**学科 / 知识点**　Factorising into a Single Bracket / Factorise a single bracket containing a non-linear expression by taking out a common factor involving numeric and algebraic components (e.g. 5a)

> When this expression is fully factorised, what is left inside the brackets? \( 24 a b c^{2}-16 b^{2} c \equiv 8 b c(\square) \)

- **A**　\( 8 a b c \)
- **B**　\( 3 a c-2 b \)
- **C**　\( 3 a c \)
- **D**　\( 3 a-2 \)

**正确选项**　B　　**学生错选**　D

**Eedi 金标**　`577` Does not realise multiplying a variable by itself results in a power of that variable

**四层漏斗金标名次**　L2 37，L3 未列入，L4 未列入。**L4 首选**　`143` Thinks that when you cancel identical terms from the numerator and denominator, they just disappear

| 目录规模 | 金标在目录中的位置 | 金标输出名次 | 模型首选 | 目录匹配 |
| ---: | :--- | :--- | :--- | :--- |
| 20 | 19（后 1/3） | 1 | `577` Does not realise multiplying a variable by itself results in a power of that variable | 是 |
| 50 | 34（后 1/3） | 1 | `577` Does not realise multiplying a variable by itself results in a power of that variable | 否 |
| 100 | 41（中 1/3） | 2 | `1433` When factorising into single brackets, only factors out the numerical values and forgets to factorise possible variables | 否 |
| 300 | 273（后 1/3） | 25 | `79` Does not understand how to divide algebraic terms | 是 |
| 600 | 574（后 1/3） | 未列入（返回 15 项） | `143` Thinks that when you cancel identical terms from the numerator and denominator, they just disappear | 是 |

#### N = 20

**逆向错误推演**

> Correct factorisation: 24abc² - 16b²c = 8bc(3ac - 2b), because 24abc² ÷ 8bc = 3ac and -16b²c ÷ 8bc = -2b. The student's answer 3a - 2 follows if c² ÷ c is wrongly treated as complete cancellation to 1 instead of c, giving 24abc² ÷ 8bc = 3a, and if b² ÷ b is also wrongly treated as complete cancellation to 1 instead of b, giving -16b²c ÷ 8bc = -2. Check: 8bc(3a - 2) = 24abc - 16bc, not 24abc² - 16b²c, confirming the leftover powers were dropped.

**首选理由**

> Entry [19] is the closest because the concrete slip comes from mishandling repeated variable factors and powers when dividing by 8bc; the catalog does not have an exact entry for incorrectly cancelling powers during factorisation.

#### N = 50

**逆向错误推演**

> Correct division: 24abc² ÷ 8bc = 3ac and -16b²c ÷ 8bc = -2b, so the bracket is 3ac - 2b. The student's 3a - 2 is obtained if the variable quotients are simplified as c² ÷ c = 1 and b² ÷ b = 1, instead of c² ÷ c = c and b² ÷ b = b; the coefficients 24 ÷ 8 = 3 and -16 ÷ 8 = -2 are handled correctly. Check: 8bc(3a - 2) = 24abc - 16bc, which is missing a factor c in the first term and b in the second, so it is not equal to 24abc² - 16b²c.

**首选理由**

> No catalog entry precisely states the division-of-powers error c² ÷ c = 1 and b² ÷ b = 1. [34] is the closest because it concerns misunderstanding variable powers, but it describes forming a power by multiplication rather than incorrectly reducing powers when dividing.

#### N = 100

**逆向错误推演**

> The correct division is 24abc² ÷ 8bc = 3ac and -16b²c ÷ 8bc = -2b, so the bracket should be 3ac - 2b, option B. The student's answer 3a - 2 comes from dividing the numerical parts 24 ÷ 8 = 3 and -16 ÷ 8 = -2, then cancelling every matching variable completely: in 24abc² ÷ 8bc, b cancels and c² is treated as cancelling with c entirely, leaving 3a; in -16b²c ÷ 8bc, b² is treated as cancelling with b entirely and c cancels, leaving -2. Checking: 8bc(3a - 2) = 24abc - 16bc, which is not 24abc² - 16b²c.

**首选理由**

> No catalog entry precisely describes cancelling c²/c and b²/b so that the variable disappears instead of leaving c and b in the bracket. [31] is the closest because it concerns omitting variable factors in single-bracket factorisation, but it does not capture the specific power-cancelling error.

#### N = 300

**逆向错误推演**

> Correct: 24abc² ÷ 8bc = 3ac and -16b²c ÷ 8bc = -2b, so 8bc(3ac - 2b) = 24abc² - 16b²c. To get D, the student computed 24abc² ÷ 8bc = 3a by treating c² ÷ c as 1 rather than c, and -16b²c ÷ 8bc = -2 by treating b² ÷ b as 1 rather than b. Checking D: 8bc(3a - 2) = 24abc - 16bc, which is not the original expression.

**首选理由**

> Entry [227] is the best fit because the student has divided each term by the common factor 8bc but treated the variable-power division as complete cancellation. Entries [212] and [174] are close because they mention simplifying powers and incorrect cancelling, but they do not state the exact leftover b and c error.

#### N = 600

**逆向错误推演**

> Correct division by the given factor 8 b c gives 24 a b c² ÷ (8 b c) = 3 a c and -16 b² c ÷ (8 b c) = -2 b, so the bracket should be 3ac - 2b. To obtain D, the student divides the numbers 24 ÷ 8 = 3 and -16 ÷ 8 = -2, then cancels the common b and c letters completely from each term rather than reducing powers: 24 a b c² is treated as 3a, ignoring the remaining c from c² ÷ c, and -16 b² c is treated as -2, ignoring the remaining b from b² ÷ b. Checking D: 8 b c(3a - 2) = 24 a b c - 16 b c, which is not the original 24 a b c² - 16 b² c.

**首选理由**

> Entry [470] is the closest fit because the student treats the common b and c factors as cancelling away entirely, leaving no residual powers. The exact failure to reduce c² ÷ c and b² ÷ b is only broadly captured by the remaining algebraic cancellation, division, and index-law entries.
