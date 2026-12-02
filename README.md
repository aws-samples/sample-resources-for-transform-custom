# AWS Transform custom Blog Samples

A collection of sample transformation definitions for [AWS Transform custom](https://aws.amazon.com/transform/custom/). They accompany blog posts on application modernisation. Each transformation definition is a `SKILL.md` file plus its reference material and scripts, and you can run it with AWS Transform custom to reproduce the results in the post.

## Contents

| Sample | Description |
|---|---|
| [java-modernisation/legacy-java-app-generator](java-modernisation/legacy-java-app-generator/) | Builds, for educational purpose only, a deliberately legacy Jakarta EE 8 (`javax.*`) Inventory & Order Management app from scratch: a Java 11 multi-module Maven EAR for WildFly with EOL libraries and an AngularJS 1.x frontend. You can use it as the input for later modernization transformations. |
| [break-the-monolith/monolith-domain-split](break-the-monolith/monolith-domain-split/) | Identifies, without changing the source code, the business domains of a large monolith (1M+ LOC) and maps each file to exactly one domain. You can use the resulting list of domains as the input for one `AWS/comprehensive-codebase-analysis` or `AWS/business-rules-extraction` run per domain. |
