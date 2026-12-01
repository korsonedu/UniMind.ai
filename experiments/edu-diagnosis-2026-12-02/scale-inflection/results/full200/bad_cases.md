# Eedi 全库直出与四层漏斗分歧案例

从同批 201 个错项中分别展示两种方法各自首中的分歧案例，每组最多 5 例。
优先展示另一方未列入金标的案例，其余按另一方金标名次数字从大到小选取。同名次沿用实验取样顺序，优先选不同题。名次基于清洗后的实际排序，和主实验的计分规则一致。

四层 L2、L3 为首轮排名，表格所列四层名次为终态排名。模型输出摘录保留原文。

| 错项 | Eedi 金标 | 全库直出名次 | 四层终态名次 | 四层首轮 L2 |
| --- | --- | ---: | ---: | ---: |
| [688_B](#688_b) | Does not know the meaning of the word parallel | 1 | 未列入 | 未召回 |
| [335_D](#335_d) | Does not understand the effect of consecutive operations | 1 | 未列入 | 未召回 |
| [1833_B](#1833_b) | Does not understand when like terms can be collected | 1 | 未列入 | 未召回 |
| [1577_B](#1577_b) | Thinks there are 10cl in a litre | 1 | 未列入 | 未召回 |
| [868_A](#868_a) | Does not copy a given method accurately | 1 | 未列入 | 未召回 |
| [1777_A](#1777_a) | When solving a problem that requires an inverse operation (e.g. missing number problems), does the original operation | 未列入 | 1 | 9 |
| [1476_B](#1476_b) | Does not understand the term quadratic | 未列入 | 1 | 40 |
| [19_A](#19_a) | When subtracting fractions, subtracts the numerators and multiplies the denominators | 未列入 | 1 | 1 |
| [267_D](#267_d) | Does not understand laws of indices | 8 | 1 | 7 |
| [1501_C](#1501_c) | Thinks you can divide terms by different factors when simplifying an algebraic fraction | 8 | 1 | 2 |

## 全库直出首中、四层漏斗未首中

同批共有 36 个错项满足条件，以下展示 5 个。
这些案例中，四层首轮 L2 漏召回 5 个金标，终态共有 5 个金标未列入。

### 688_B

**考点** Recognise the angles on a straight line relationship

> What is the relationship between these two angles? 【图示描述 Angles around a point made up of two angles: a green one and a pink one】

- **A**　They are equal
- **B**　They are parallel
- **C**　They add together to make
  \[
  180^{\circ}
  \]
- **D**　They add together to make
  \[
  360^{\circ}
  \]

**正确选项** C · **学生错选** B

**Eedi 金标** `114` Does not know the meaning of the word parallel。正序目录位置 115（前 1/3）。

| 方法 | 输出首选 | 金标终态名次 |
| --- | --- | ---: |
| 全库直出 | `114` Does not know the meaning of the word parallel | 1 |
| 四层漏斗 | `1389` Mistakes lines as parallel | 未列入（返回 25 项） |

**四层路径**　首轮 L2 前 64 未召回，首轮 L3 未列入重排名单，金标进入首轮 L4 重审名单（否）。

**全库逆向推演**

> Correct fact: the two adjacent angles form a straight line, so green + pink = 180°, which is option C. To obtain option B, the student looks at the two straight arms or rays that bound the angles and treats 'parallel' as a possible relationship between the angles themselves. An angle is a size, so it cannot be parallel; only lines can be parallel. This does not verify any angle sum, whereas the straight-line fact verifies 180°.

**全库首选理由**

> The chosen answer uses the term 'parallel' for the relationship between two angles, which most directly reflects not knowing the meaning or correct use of 'parallel' as in [115]; related parallel/perpendicular vocabulary confusions are ranked next. The catalog lacks an exact entry for misapplying line vocabulary to angles, so confidence is not high.

**四层 L1 逆向推演**

> The diagram is interpreted as asking about the orientation of two lines rather than about the sizes of the two angles, so the angle pair is described as 'parallel'; this selects option B without using any angle-sum relationship.

### 335_D

**考点** Recognise and use efficient strategies for mental subtraction

> Jo and Paul are discussing mental addition and subtraction strategies.
>
> Jo says a good way to add \( 19 \) is to add \( 10 \), then another \( 10 \) and then subtract \( 1 \).
>
> Paul says a good way to subtract \( 19 \) is to subtract \( 10 \), then another \( 10 \) and then add \( 1 \).
>
> Who is correct?

- **A**　Only
  Jo
- **B**　Only
  Paul
- **C**　Both Jo and Paul
- **D**　Neither is correct

**正确选项** C · **学生错选** D

**Eedi 金标** `1338` Does not understand the effect of consecutive operations。正序目录位置 1,339（中 1/3）。

| 方法 | 输出首选 | 金标终态名次 |
| --- | --- | ---: |
| 全库直出 | `1338` Does not understand the effect of consecutive operations | 1 |
| 四层漏斗 | `1811` Believes that the compensation strategy for the multiplication of 2 numbers can only be used one way round. | 未列入（返回 25 项） |

**四层路径**　首轮 L2 前 64 未召回，首轮 L3 未列入重排名单，金标进入首轮 L4 重审名单（否）。救援轮保留首轮排序。

**全库逆向推演**

> Correct check: Jo's method gives n + 10 + 10 − 1 = n + 19, and Paul's method gives n − 10 − 10 + 1 = n − 19, so both are correct. A plausible route to D is that the student combines the two 10s as 20 but ignores the compensating −1 or +1, so Jo looks like adding 20 rather than 19 and Paul looks like subtracting 20 rather than 19; therefore neither appears correct and they choose D.

**全库首选理由**

> Entry 1339 best explains the failure to understand the cumulative effect of consecutive operations such as +10, +10, −1 and −10, −10, +1; entry 1859 is close because it names failure to compensate in subtraction, but it does not cover both operations in this question.

**四层 L1 逆向推演**

> Using the rule that the adjustment for a nearby round number must go in the same direction as the main operation: adding 19 would be done as add 20 then add 1, so Jo's add 20 then subtract 1 is judged wrong; subtracting 19 would be done as subtract 20 then subtract 1, so Paul's subtract 20 then add 1 is judged wrong. Therefore both strategies are rejected, giving 'Neither is correct'.

### 1833_B

**考点** Determine the function of a single function machine used to create an algebraic expression

> Tom and Katie are discussing this function machine 【图示描述 A function machine with 3 rectangles in a row, joined by arrows pointing from left to right. The first rectangle on the left has "input" written above it and "m" written inside it. The middle rectangle is empty and the final rectangle has "output" written above it and "4m" written inside it.】 Tom says the function could be \( +3 m \)
>
> Katie says the function could be \( \times 4 \)
>
> Who do you agree with?

- **A**　Only Tom
- **B**　Only Katie
- **C**　Both Tom and Katie
- **D**　Neither is correct

**正确选项** C · **学生错选** B

**Eedi 金标** `436` Does not understand when like terms can be collected。正序目录位置 437（前 1/3）。

| 方法 | 输出首选 | 金标终态名次 |
| --- | --- | ---: |
| 全库直出 | `436` Does not understand when like terms can be collected | 1 |
| 四层漏斗 | `1866` Confuses additive and multiplicative relationships | 未列入（返回 25 项） |

**四层路径**　首轮 L2 前 64 未召回，首轮 L3 未列入重排名单，金标进入首轮 L4 重审名单（否）。

**全库逆向推演**

> The correct check is: with input m, the rule ×4 gives m × 4 = 4m; the rule +3m gives m + 3m = 4m. So both Tom and Katie are correct. The student chose only Katie, so they must have rejected +3m. A likely faulty step is failing to combine m and 3m as like terms, possibly by not treating m as 1m, so m + 3m is not recognised as 4m. Then only ×4 appears to produce 4m.

**全库首选理由**

> Entry 437 best explains rejecting Tom: the student does not recognise m and 3m as like terms that combine to 4m. Entry 529 is closely related because treating m as having an implicit coefficient of 1 is exactly what makes m + 3m = 4m work.

**四层 L1 逆向推演**

> Applying the rule “only multiplicative transformations are valid”: for input m, Katie’s ×4 gives m × 4 = 4m, so it is accepted; Tom’s +3m would give m + 3m = 4m, but it is rejected because it is additive. This leaves only Katie, matching choice B.

### 1577_B

**考点** Convert between cl and l

> \[
> 30 \text { centilitres }=\bigstar \text { litres }
> \]
> What should replace the star?

- **A**　\( 3000 \)
- **B**　\( 3 \)
- **C**　\( 0.3 \)
- **D**　\( 0.03 \)

**正确选项** C · **学生错选** B

**Eedi 金标** `187` Thinks there are 10cl in a litre。正序目录位置 188（前 1/3）。

| 方法 | 输出首选 | 金标终态名次 |
| --- | --- | ---: |
| 全库直出 | `187` Thinks there are 10cl in a litre | 1 |
| 四层漏斗 | `944` When dividing involving a power of 10, gives an answer 10 times bigger than it should be | 未列入（返回 25 项） |

**四层路径**　首轮 L2 前 64 未召回，首轮 L3 未列入重排名单，金标进入首轮 L4 重审名单（否）。

**全库逆向推演**

> Correct conversion: 1 litre = 100 centilitres, so 30 centilitres ÷ 100 = 0.3 litres. The student chose 3, which comes from treating 1 litre as 10 centilitres: 30 ÷ 10 = 3. Check: using the wrong conversion 10 cl = 1 l gives 30 cl = 3 l, exactly matching option B.

**全库首选理由**

> Entry 188 directly explains the wrong answer: believing there are 10 cl in a litre makes 30 cl equal 3 litres rather than 0.3 litres.

**四层 L1 逆向推演**

> Applying the rule of dividing by 10 when converting centilitres to litres: 30 cl ÷ 10 = 3 L, which matches option B.

### 868_A

**考点** Recognise and use efficient strategies for mental addition

> This is how Ron calculates the answer to \( 46+28 \) mentally "\( 46+20 \) is equal to \( 66 \). Then I am going to add on the \( 8\). \(66+8=74 \)" Ron uses the same method to calculate \( 37+56 \). Which of the following shows how he would do this?

- **A**　\( \begin{array}{c}37+6=43 \\ 43+50=93\end{array} \)
- **B**　\( \begin{array}{c}37+50=87 \\ 87+6=93\end{array} \)
- **C**　\( \begin{array}{c}30+50=80 \\ 7+6=13 \\ 80+13=93\end{array} \)
- **D**　\( \begin{array}{c}7+6=13 \\ 30+13=43 \\ 43+50=93\end{array} \)

**正确选项** B · **学生错选** A

**Eedi 金标** `2438` Does not copy a given method accurately。正序目录位置 2,439（后 1/3）。

| 方法 | 输出首选 | 金标终态名次 |
| --- | --- | ---: |
| 全库直出 | `2438` Does not copy a given method accurately | 1 |
| 四层漏斗 | `345` Has treated this like an addition problem and added the ones column. | 未列入（返回 25 项） |

**四层路径**　首轮 L2 前 64 未召回，首轮 L3 未列入重排名单，金标进入首轮 L4 重审名单（否）。救援轮保留首轮排序。

**全库逆向推演**

> Ron's method adds the tens part of the second number first, then the ones. Correctly: 56 = 50 + 6, so 37 + 50 = 87 and 87 + 6 = 93, which is option B. The student chose option A: 37 + 6 = 43, then 43 + 50 = 93. This is arithmetically correct, but it reverses Ron's ordering by adding the ones before the tens, so it does not copy the modelled tens-then-ones strategy.

**全库首选理由**

> Entry 2439 best explains choosing a different valid procedure instead of accurately copying the given method; no catalog entry specifically names reversing the tens-and-ones order in mental addition.

**四层 L1 逆向推演**

> Applying the rule 'add the ones part first': split 56 into 6 and 50; 37 + 6 = 43, then 43 + 50 = 93, which is option A.

## 四层漏斗首中、全库直出未首中

同批共有 13 个错项满足条件，以下展示 5 个。
这些案例的金标都在全库输入中，直出返回的列表漏掉其中 3 个。

### 1777_A

**考点** Solve missing number mental multiplication questions

> What number belongs in the box to make the calculation correct?
>
>
> \[
> 6 \times \square=108
> \]

- **A**　\( 648 \)
- **B**　\( 11 \)
- **C**　\( 102 \)
- **D**　\( 18 \)

**正确选项** D · **学生错选** A

**Eedi 金标** `2271` When solving a problem that requires an inverse operation (e.g. missing number problems), does the original operation。正序目录位置 2,272（后 1/3）。

| 方法 | 输出首选 | 金标终态名次 |
| --- | --- | ---: |
| 全库直出 | `1074` Multiplies rather than divides | 未列入（返回 10 项） |
| 四层漏斗 | `2271` When solving a problem that requires an inverse operation (e.g. missing number problems), does the original operation | 1 |

**四层路径**　首轮 L2 第 9，首轮 L3 第 4，金标进入首轮 L4 重审名单（是）。

**全库逆向推演**

> The correct calculation is 108 ÷ 6 = 18, since 6 × 18 = 108. The student instead multiplied 108 × 6 = 648, which exactly matches option A. This shows they used the same operation, multiplication, rather than the inverse operation, division, to find the missing factor.

**全库首选理由**

> Catalog entry 1075 directly states the error of multiplying rather than dividing, producing 108 × 6 = 648 instead of 108 ÷ 6 = 18. Entry 1215 also matches because the student repeats multiplication instead of using the inverse operation.

**四层 L1 逆向推演**

> Apply the wrong rule: multiply the known factor by the result instead of dividing. 108 × 6 = 648, which matches option A.

### 1476_B

**考点** Recognise a Fibonacci sequence expressed as a pattern

> Which of the following is the best way to describe this sequence: 【图示描述 A pattern with 6 terms made of green and red dots. The first term is a green dot, the second a red dot, the third is one red and one green dot. The fourth term is made of one green and two red dots. The fifth term is made from two green dots and three red dots. The sixth term is made of five red dots and three green dots. 】

- **A**　Linear
- **B**　Quadratic
- **C**　Geometric
- **D**　Fibonacci

**正确选项** D · **学生错选** B

**Eedi 金标** `1388` Does not understand the term quadratic。正序目录位置 1,389（中 1/3）。

| 方法 | 输出首选 | 金标终态名次 |
| --- | --- | ---: |
| 全库直出 | `2228` Does not know what a Fibonacci sequence is | 未列入（返回 17 项） |
| 四层漏斗 | `1388` Does not understand the term quadratic | 1 |

**四层路径**　首轮 L2 第 40，首轮 L3 第 4，金标进入首轮 L4 重审名单（是）。救援轮保留首轮排序。

**全库逆向推演**

> The dot counts by term are (1 green, 0 red), (0 green, 1 red), (1 green, 1 red), (1 green, 2 red), (2 green, 3 red), (3 green, 5 red). Their totals are 1, 1, 2, 3, 5, 8, and each new term is the sum of the previous two terms, so the sequence is Fibonacci. A plausible wrong path is to see totals 1, 1, 2, 3, 5, 8 and note that the first differences are 0, 1, 1, 2, 3, not constant, then wrongly conclude it must be quadratic because it is not linear. Checking the second differences gives 1, 0, 1, 1, which are not constant, so a quadratic classification is invalid.

**全库首选理由**

> Entry 2229 is the most specific because the student fails to recognize the Fibonacci add-the-previous-two rule in the dot pattern, which is the key construct being tested. The choice of quadratic is then a secondary misclassification; no catalog entry directly states that a Fibonacci pattern is mistaken for a quadratic one.

**四层 L1 逆向推演**

> Counts the total dots in each term: 1, 1, 2, 3, 5, 8. Finds first differences 0, 1, 1, 2, 3; because they are not constant and the sequence is increasing, labels it quadratic (B), without testing the Fibonacci rule 1+1=2, 1+2=3, 2+3=5, 3+5=8.

### 19_A

**考点** Subtract algebraic fractions where the denominators are single terms and are not multiples of each other

> Express the following as a single fraction, writing your answer as simply as possible: \( \frac{1}{s}-\frac{t}{3} \)

- **A**　\( \frac{1-t}{3 s} \)
- **B**　\( \frac{s-3 t}{3 s} \)
- **C**　\( \frac{3-s t}{3 s} \)
- **D**　\( \frac{1-t}{s-3} \)

**正确选项** C · **学生错选** A

**Eedi 金标** `1916` When subtracting fractions, subtracts the numerators and multiplies the denominators。正序目录位置 1,917（后 1/3）。

| 方法 | 输出首选 | 金标终态名次 |
| --- | --- | ---: |
| 全库直出 | `1655` When adding fractions, changes to common denominator but leaves numerators the same | 未列入（返回 15 项） |
| 四层漏斗 | `1916` When subtracting fractions, subtracts the numerators and multiplies the denominators | 1 |

**四层路径**　首轮 L2 第 1，首轮 L3 第 1，金标进入首轮 L4 重审名单（是）。

**全库逆向推演**

> Correctly, 1/s - t/3 = (1×3)/(s×3) - (t×s)/(3×s) = 3/(3s) - st/(3s) = (3 - st)/(3s), which is option C. The student instead uses the common denominator 3s but leaves the numerators as 1 and t: (1 - t)/(3s), giving option A. This shows that the numerators were not scaled when making equivalent fractions.

**全库首选理由**

> Entry 1656 directly describes changing to a common denominator while leaving the numerators unchanged, which produces exactly (1 - t)/(3s). Entry 2235 is very similar, but 1656 more specifically describes the fraction-combination step used here.

**四层 L1 逆向推演**

> Apply the rule (a/b) − (c/d) = (a − c)/(b × d): (1/s) − (t/3) becomes (1 − t)/(s × 3) = (1 − t)/(3s), which matches option A.

### 267_D

**考点** Calculate questions involving the power law of indices with positive integer powers

> \( \left(5^{4}\right)^{3}= \)

- **A**　\( 5^{12} \)
- **B**　\( 5^{7} \)
- **C**　\( 125^{12} \)
- **D**　None of these options

**正确选项** A · **学生错选** D

**Eedi 金标** `1921` Does not understand laws of indices。正序目录位置 1,922（后 1/3）。

| 方法 | 输出首选 | 金标终态名次 |
| --- | --- | ---: |
| 全库直出 | `2473` Has cubed the base number and the power | 8 |
| 四层漏斗 | `1921` Does not understand laws of indices | 1 |

**四层路径**　首轮 L2 第 7，首轮 L3 第 3，金标进入首轮 L4 重审名单（是）。救援轮保留首轮排序。

**全库逆向推演**

> Correct reasoning: (5^4)^3 = 5^(4×3) = 5^12, so A. A route to D is to treat the outer cube as cubing both the base and the exponent: 5^3 = 125 and 4^3 = 64, giving 125^64. Check: 125^64 is not equal to 5^12, 5^7, or 125^12, so the student selects 'None of these' (D).

**全库首选理由**

> Entry 2474 best fits because it specifically describes cubing both the base and the power, which produces 125^64 and therefore leads to selecting D. Entry 1138 is close but refers specifically to squaring, while entry 1886 would usually give 5^7 and match option B, not D.

**四层 L1 逆向推演**

> Applying the incorrect rule (a^m)^n = a^(m^n) gives (5^4)^3 = 5^(4^3) = 5^64. Since 5^64 is not equal to 5^12, 5^7, or 125^12, the listed choice matching this result is D.

### 1501_C

**考点** Simplify an algebraic fraction by factorising both the numerator and denominator

> Simplify the following, if possible: \( \frac{4 t^{2}+1}{4 t-2} \)

- **A**　\( t+1 \)
- **B**　\( t+\frac{1}{2} \)
- **C**　\( t-\frac{1}{2} \)
- **D**　Does not simplify

**正确选项** D · **学生错选** C

**Eedi 金标** `2398` Thinks you can divide terms by different factors when simplifying an algebraic fraction。正序目录位置 2,399（后 1/3）。

| 方法 | 输出首选 | 金标终态名次 |
| --- | --- | ---: |
| 全库直出 | `1755` Incorrectly factorises a quadratic | 8 |
| 四层漏斗 | `2398` Thinks you can divide terms by different factors when simplifying an algebraic fraction | 1 |

**四层路径**　首轮 L2 第 2，首轮 L3 第 3，金标进入首轮 L4 重审名单（是）。

**全库逆向推演**

> Correct simplification: 4t−2 = 2(2t−1), and 4t²+1 has no common factor with 2t−1, so (4t²+1)/(4t−2) does not simplify (D). To get C, the student would have to incorrectly factorise the numerator as 4t²+1 = (2t−1)², even though (2t−1)² = 4t²−4t+1. Then ((2t−1)²)/(2(2t−1)) = (2t−1)/2 = t−1/2. Check: (t−1/2)(4t−2) = 4t²−4t+1, not 4t²+1.

**全库首选理由**

> The answer t−1/2 is obtained by mis-factorising 4t²+1 as (2t−1)² and then cancelling with 4t−2 = 2(2t−1). The catalog does not have a more specific entry for forgetting the cross term in a perfect square, so entry [1756] is the closest broad match.

**四层 L1 逆向推演**

> Apply termwise division to the numerator and denominator: (4t² + 1) ÷ (4t - 2) is treated as (4t² ÷ 4t) + (1 ÷ -2) = t - 1/2, which matches option C.

[正序原始轨迹](traces.jsonl) · [主报告](report.md)
